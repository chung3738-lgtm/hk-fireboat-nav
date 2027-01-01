#!/usr/bin/env python3
"""
Daily HKFSD fleet auditor & auto-sync script.
1. Checks the official HKFSD Fireboat Gallery (CHI & ENG) for added/removed/renamed vessels.
2. Scans sequential HKFSD MMSI neighborhood blocks on ShipFinder for newly commissioned vessels
   or replacement MMSIs for offline fleet entries.
3. Updates fleet_roster.json if changed, refreshes vessels.json via update_vessels.main(),
   and writes fleet_status.json + fleet_changelog.json.
"""
import concurrent.futures
import datetime as dt
import html as html_lib
import json
import os
import re
import sys
import urllib.request

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SCRIPT_DIR)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import update_vessels

ROSTER_PATH = os.path.join(ROOT, "fleet_roster.json")
VESSELS_PATH = os.path.join(ROOT, "vessels.json")
STATUS_PATH = os.path.join(ROOT, "fleet_status.json")
CHANGELOG_PATH = os.path.join(ROOT, "fleet_changelog.json")

HKT = dt.timezone(dt.timedelta(hours=8))

OFFICIAL_CHI_URL = "https://www.hkfsd.gov.hk/chi/aboutus/gallery/fireboat/"
OFFICIAL_ENG_URL = "https://www.hkfsd.gov.hk/eng/aboutus/gallery/fireboat/"

# Verified retired or bogus/unrelated MMSIs to ignore permanently
IGNORED_MMSIS = {"477995412", "477995417", "477995977", "477997176"}

SCAN_RANGES = [
    range(477997220, 477997260),  # around new FB2 (477997224)
    range(477997174, 477997192),  # after Speedboat 8 (477997173)
    range(477997078, 477997105),  # around CB2 (477997077) & FB12 (477997085)
    range(477996964, 477996978),  # after FB11 (477996963)
    range(477996944, 477996954),  # after SB22 (477996943)
    range(477996171, 477996180),  # after DIVING 3 (477996170)
]

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/122.0 Safari/537.36"


def load_json(path, default):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return default
    return default


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def fetch_text(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    return urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", errors="ignore")


def parse_gallery_links(page_html):
    links = re.findall(r'<a[^>]+href="([^"]*fireboat/[^"]+\.html)"[^>]*>(.*?)</a>', page_html, re.S | re.I)
    items = {}
    for href, raw_label in links:
        slug = os.path.basename(href.split("?", 1)[0].strip())
        if not slug or slug.lower() == "index.html":
            continue
        label = re.sub(r"<[^>]+>", "", raw_label)
        label = html_lib.unescape(re.sub(r"\s+", " ", label)).strip()
        if not label:
            continue
        if slug not in items:
            items[slug] = label
    return items


def fetch_official_gallery():
    chi_map = parse_gallery_links(fetch_text(OFFICIAL_CHI_URL))
    eng_map = parse_gallery_links(fetch_text(OFFICIAL_ENG_URL))
    slugs = sorted(set(chi_map.keys()) | set(eng_map.keys()))
    if len(slugs) < 10:
        raise RuntimeError(f"Unexpectedly few official HKFSD gallery items ({len(slugs)})")
    # Preserve Chinese page ordering when possible, then append any eng-only slugs
    ordered_slugs = list(chi_map.keys()) + [s for s in eng_map.keys() if s not in chi_map]
    items = []
    for slug in ordered_slugs:
        items.append({
            "slug": slug,
            "chi": chi_map.get(slug, eng_map.get(slug, slug)),
            "eng": eng_map.get(slug, chi_map.get(slug, slug)),
            "url": f"https://www.hkfsd.gov.hk/chi/aboutus/gallery/fireboat/{slug}",
        })
    return items


def clean_ship_name(raw_title):
    t = html_lib.unescape(raw_title or "").strip()
    # ShipFinder titles look like: "HKFSD FIREBOAT 12 - Live Vessel Position" or "DIVING 2, SAR - ..."
    t = re.split(r"\s+-\s+|\s*\|\s*|,", t, maxsplit=1)[0].strip()
    return re.sub(r"\s+", " ", t)


def is_hkfsd_ship(raw_title, ship_name):
    tu = (raw_title or "").upper()
    if "HKFSD" in tu:
        return True
    if re.match(r"^(?:DIVING\s*\d+|SB2\d)\b", ship_name or "", re.I):
        return True
    return False


def infer_vessel_meta(ship_name, mmsi):
    up = ship_name.upper()
    m = re.search(r"FIREBOAT\s*(\d+)", up)
    if m:
        num = m.group(1)
        return {
            "id": f"FB{num}",
            "category": "fireboat",
            "name": f"{num}號滅火輪",
            "nameEn": ship_name,
            "base": "香港水域調配",
            "size": "—",
            "role": "消防滅火輪（AIS 自動偵測）",
        }
    m = re.search(r"COMMAND\s*BOAT\s*(\d+)", up)
    if m:
        num = m.group(1)
        return {
            "id": f"CB{num}",
            "category": "command",
            "name": f"指揮船 {num} 號",
            "nameEn": ship_name,
            "base": "機場海上救援局",
            "size": "—",
            "role": "海上救援指揮船（AIS 自動偵測）",
        }
    m = re.search(r"DIVING\s*(\d+)", up)
    if m:
        num = m.group(1)
        return {
            "id": f"DIV{num}",
            "category": "diving",
            "name": f"潛水支援快艇（{num}號）",
            "nameEn": ship_name,
            "base": "昂船洲潛水基地",
            "size": "—",
            "role": "潛水支援搜救快艇（AIS 自動偵測）",
        }
    if "DSV" in up or "DIVING SUPPORT" in up:
        return {
            "id": "DSV",
            "category": "diving",
            "name": "潛水支援船 (DSV)",
            "nameEn": ship_name,
            "base": "昂船洲潛水基地",
            "size": "—",
            "role": "潛水支援主力船（AIS 自動偵測）",
        }
    m = re.search(r"SPEED\s*BOAT\s*(\d+)", up)
    if m:
        num = m.group(1)
        return {
            "id": f"SB{num}",
            "category": "speedboat",
            "name": f"快艇 {num} 號",
            "nameEn": ship_name,
            "base": "香港水域調配",
            "size": "—",
            "role": "高速海上搜救快艇（AIS 自動偵測）",
        }
    m = re.search(r"\bSB\s*(\d+)\b", up)
    if m:
        num = m.group(1)
        return {
            "id": f"SB{num}",
            "category": "speedboat",
            "name": f"快艇 SB{num}",
            "nameEn": ship_name,
            "base": "香港水域調配",
            "size": "—",
            "role": "搜救支援快艇（AIS 自動偵測）",
        }
    return {
        "id": f"FSD{mmsi[-3:]}",
        "category": "speedboat",
        "name": ship_name,
        "nameEn": ship_name,
        "base": "香港水域調配",
        "size": "—",
        "role": "香港消防處船隻（AIS 自動偵測）",
    }


def scan_one_mmsi(mmsi):
    url = f"https://www.shipfinder.com/ship/detail/mmsi/{mmsi}"
    try:
        page_html = fetch_text(url, timeout=10)
    except Exception:
        return None
    mt = re.search(r"<title>([^<]+)</title>", page_html, re.I)
    raw_title = mt.group(1).strip() if mt else ""
    ship_name = clean_ship_name(raw_title)
    if not is_hkfsd_ship(raw_title, ship_name):
        return None

    lat_s = update_vessels.extract_id(page_html, "ais-_lat")
    lon_s = update_vessels.extract_id(page_html, "ais-_lon")
    lat = update_vessels.parse_ddm(lat_s)
    lon = update_vessels.parse_ddm(lon_s)
    if lat is None or lon is None:
        m_pos = re.search(r"(\d+-[\d\.]+\s*[NS])\s*,\s*(\d+-[\d\.]+\s*[EW])", page_html)
        if m_pos:
            lat = update_vessels.parse_ddm(m_pos.group(1))
            lon = update_vessels.parse_ddm(m_pos.group(2))

    # Strict Hong Kong marine bounds guard
    if lat is None or lon is None or not (21.85 <= lat <= 22.56 and 113.50 <= lon <= 114.85):
        return None

    return {"mmsi": str(mmsi), "shipName": ship_name, "lat": lat, "lon": lon}


def discover_new_vessels(known_mmsis):
    candidates = []
    seen = set()
    for rng in SCAN_RANGES:
        for m in rng:
            ms = str(m)
            if ms in seen or ms in known_mmsis or ms in IGNORED_MMSIS:
                continue
            seen.add(ms)
            candidates.append(ms)

    found = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
        for res in ex.map(scan_one_mmsi, candidates):
            if res:
                found.append(res)
    return found


def main():
    now_hkt = dt.datetime.now(HKT)
    today_str = now_hkt.strftime("%Y-%m-%d")
    checked_at = now_hkt.strftime("%Y-%m-%d %H:%M HKT")

    roster = load_json(ROSTER_PATH, {
        "updated": today_str,
        "officialGalleryCount": 0,
        "officialGalleryItems": [],
        "vessels": update_vessels.DEFAULT_FLEET,
    })
    prev_gallery = roster.get("officialGalleryItems") or []
    vessels = roster.get("vessels") or list(update_vessels.DEFAULT_FLEET)
    changelog = load_json(CHANGELOG_PATH, [])
    prev_status = load_json(STATUS_PATH, {})
    prev_vessels_data = load_json(VESSELS_PATH, {"vessels": []})
    prev_vessels_by_id = {v["id"]: v for v in prev_vessels_data.get("vessels", [])}

    is_bootstrap = len(prev_gallery) == 0 and len(changelog) == 0
    roster_dirty = False
    details = []
    change_counts = {
        "officialAdded": [],
        "officialRemoved": [],
        "officialRenamed": [],
        "aisDiscovered": [],
        "mmsiReplaced": [],
    }

    # 1. Official HKFSD gallery audit
    official_ok = False
    official_warn = ""
    current_gallery = prev_gallery
    try:
        fetched = fetch_official_gallery()
        official_ok = True
        current_gallery = fetched
        if is_bootstrap:
            roster["officialGalleryItems"] = current_gallery
            roster["officialGalleryCount"] = len(current_gallery)
            roster_dirty = True
            print(f"Official HKFSD gallery baseline initialized: {len(current_gallery)} items")
        else:
            prev_by_slug = {it["slug"]: it for it in prev_gallery}
            curr_by_slug = {it["slug"]: it for it in current_gallery}
            added_slugs = [s for s in curr_by_slug if s not in prev_by_slug]
            removed_slugs = [s for s in prev_by_slug if s not in curr_by_slug]
            for s in added_slugs:
                it = curr_by_slug[s]
                change_counts["officialAdded"].append(it["chi"])
                details.append(f"官網新增：{it['chi']} ({it['eng']})")
            for s in removed_slugs:
                it = prev_by_slug[s]
                change_counts["officialRemoved"].append(it["chi"])
                details.append(f"官網移除／退役：{it['chi']} ({it['eng']})")
            for s, it in curr_by_slug.items():
                if s in prev_by_slug:
                    old = prev_by_slug[s]
                    if old.get("chi") != it.get("chi") or old.get("eng") != it.get("eng"):
                        change_counts["officialRenamed"].append(f"{old.get('chi')} → {it.get('chi')}")
                        details.append(f"官網更名：{old.get('chi')} → {it.get('chi')}")
            if added_slugs or removed_slugs or change_counts["officialRenamed"]:
                roster["officialGalleryItems"] = current_gallery
                roster["officialGalleryCount"] = len(current_gallery)
                roster_dirty = True
            print(
                f"Official HKFSD gallery checked: {len(current_gallery)} items "
                f"(+{len(added_slugs)} / -{len(removed_slugs)} / ~{len(change_counts['officialRenamed'])})"
            )
    except Exception as e:
        official_warn = str(e)
        print(f"WARN: Official HKFSD gallery check failed: {e}")

    # 2. AIS new-vessel & replacement-MMSI discovery
    known_mmsis = {str(v["mmsi"]) for v in vessels}
    discovered = discover_new_vessels(known_mmsis)
    print(f"AIS MMSI neighborhood scan complete: {len(discovered)} new candidate(s)")

    by_id = {v["id"]: v for v in vessels}
    for hit in discovered:
        mmsi = hit["mmsi"]
        meta = infer_vessel_meta(hit["shipName"], mmsi)
        vid = meta["id"]
        if vid in by_id:
            pv = prev_vessels_by_id.get(vid, {})
            offline = (not pv.get("aisOk")) or (pv.get("lat") is None)
            if offline:
                old_mmsi = by_id[vid]["mmsi"]
                by_id[vid]["mmsi"] = mmsi
                known_mmsis.add(mmsi)
                roster_dirty = True
                change_counts["mmsiReplaced"].append(f"{vid} ({old_mmsi} → {mmsi})")
                details.append(f"更換 MMSI：{by_id[vid]['name']} ({old_mmsi} → {mmsi})")
                print(f"  REPLACED MMSI: {vid} {old_mmsi} -> {mmsi} ({hit['shipName']})")
            else:
                print(f"  SKIP candidate {mmsi} ({hit['shipName']}): {vid} already active with live AIS")
        else:
            entry = dict(meta)
            entry["mmsi"] = mmsi
            vessels.append(entry)
            by_id[vid] = entry
            known_mmsis.add(mmsi)
            roster_dirty = True
            change_counts["aisDiscovered"].append(f"{vid} {entry['name']} ({mmsi})")
            details.append(f"新增 AIS 船隻：{entry['name']}（{vid} · MMSI {mmsi}）")
            print(f"  DISCOVERED NEW VESSEL: {vid} {entry['name']} MMSI={mmsi}")

    if roster_dirty:
        roster["updated"] = today_str
        roster["vessels"] = vessels
        save_json(ROSTER_PATH, roster)
        print(f"Saved updated {ROSTER_PATH} ({len(vessels)} vessels)")

    # 3. Refresh vessels.json for the whole fleet
    update_vessels.main()
    vessels_data = load_json(VESSELS_PATH, {"liveCount": 0, "totalCount": len(vessels)})
    live_count = int(vessels_data.get("liveCount", 0))
    fleet_total = int(vessels_data.get("totalCount", len(vessels)))

    # 4. Write fleet_changelog.json & fleet_status.json
    has_changes = len(details) > 0
    if is_bootstrap:
        init_entry = {
            "date": today_str,
            "checkedAt": checked_at,
            "type": "init",
            "officialCount": len(current_gallery),
            "fleetTotal": fleet_total,
            "liveCount": live_count,
            "summary": f"啟用每日自動核對：已收錄消防處官網 {len(current_gallery)} 項艦艇資料及 {fleet_total} 艘處方船隻 AIS",
            "details": details,
        }
        changelog = [init_entry]
        save_json(CHANGELOG_PATH, changelog)
        last_change_date = today_str
        summary = init_entry["summary"]
    elif has_changes:
        parts = []
        if change_counts["officialAdded"]:
            parts.append(f"官網新增 {len(change_counts['officialAdded'])} 項")
        if change_counts["officialRemoved"]:
            parts.append(f"官網移除 {len(change_counts['officialRemoved'])} 項")
        if change_counts["officialRenamed"]:
            parts.append(f"官網更名 {len(change_counts['officialRenamed'])} 項")
        if change_counts["aisDiscovered"]:
            parts.append(f"AIS 新發現 {len(change_counts['aisDiscovered'])} 艘")
        if change_counts["mmsiReplaced"]:
            parts.append(f"更換 MMSI {len(change_counts['mmsiReplaced'])} 艘")
        summary = "偵測到船隊改動：" + "、".join(parts)
        changelog = [{
            "date": today_str,
            "checkedAt": checked_at,
            "type": "change",
            "officialCount": len(current_gallery),
            "fleetTotal": fleet_total,
            "liveCount": live_count,
            "summary": summary,
            "details": details,
        }] + changelog
        changelog = changelog[:50]
        save_json(CHANGELOG_PATH, changelog)
        last_change_date = today_str
    else:
        last_change_date = prev_status.get("lastChangeDate") or (changelog[0]["date"] if changelog else today_str)
        if official_ok:
            summary = f"與消防處官網（{len(current_gallery)} 項）及 AIS 全船隊（{fleet_total} 艘）一致，無船隻改動"
        else:
            summary = f"消防處官網暫未能連線（保留上次 {len(current_gallery)} 項資料）；已完成 AIS 掃描（{fleet_total} 艘）"

    status = {
        "lastCheckedDate": today_str,
        "lastCheckedAt": checked_at,
        "officialCheckedOk": official_ok,
        "officialCount": len(current_gallery),
        "fleetTotal": fleet_total,
        "liveCount": live_count,
        "hasChangesToday": has_changes,
        "lastChangeDate": last_change_date,
        "summary": summary,
    }
    if official_warn:
        status["warning"] = official_warn
    save_json(STATUS_PATH, status)
    print(f"SAVED {STATUS_PATH} | hasChangesToday={has_changes} | official={len(current_gallery)} | fleet={live_count}/{fleet_total}")


if __name__ == "__main__":
    main()
