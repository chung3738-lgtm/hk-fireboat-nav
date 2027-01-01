#!/usr/bin/env python3
"""Fetch latest AIS positions for the full Hong Kong Fire Services Department (HKFSD) fleet."""
import concurrent.futures
import datetime
import json
import os
import re
import urllib.request

DEFAULT_FLEET = [
    # ---- 滅火輪 (Fireboats) ----
    {"id": "FB1",  "category": "fireboat",  "mmsi": "477995445", "name": "1號滅火輪「精英號」", "nameEn": "HKFSD FIREBOAT 1 (Elite)",      "base": "中區滅火輪消防局",   "size": "43m × 10m", "role": "主力旗艦（620噸，150m水炮，101人）"},
    {"id": "FB2",  "category": "fireboat",  "mmsi": "477997224", "name": "2號滅火輪",         "nameEn": "HKFSD FIREBOAT 2",              "base": "梅窩／西南水域",     "size": "30m × 7m",  "role": "西南區滅火輪（32人）"},
    {"id": "FB3",  "category": "fireboat",  "mmsi": "477995413", "name": "3號滅火輪",         "nameEn": "HKFSD FIREBOAT 3",              "base": "銅鑼灣避風塘",       "size": "—",         "role": "後備滅火輪（48人）"},
    {"id": "FB4",  "category": "fireboat",  "mmsi": "477995446", "name": "4號滅火輪",         "nameEn": "HKFSD FIREBOAT 4",              "base": "香港仔滅火輪消防局", "size": "24m × 5m",  "role": "香港仔及南區（24人）"},
    {"id": "FB5",  "category": "fireboat",  "mmsi": "477995447", "name": "5號滅火輪",         "nameEn": "HKFSD FIREBOAT 5",              "base": "屯門滅火輪消防局",   "size": "35m × 8m",  "role": "西北水域及機場（32人）"},
    {"id": "FB6",  "category": "fireboat",  "mmsi": "477995414", "name": "6號滅火輪「卓越號」", "nameEn": "HKFSD FIREBOAT 6 (Excellence)", "base": "青衣滅火輪消防局",   "size": "43m × 10m", "role": "葵涌貨櫃碼頭／青衣油庫（100人）"},
    {"id": "FB7",  "category": "fireboat",  "mmsi": "477996375", "name": "7號滅火輪",         "nameEn": "HKFSD FIREBOAT 7",              "base": "海上救援西局／維港", "size": "—",         "role": "大型滅火輪（510人）"},
    {"id": "FB8",  "category": "fireboat",  "mmsi": "477995388", "name": "8號滅火輪",         "nameEn": "HKFSD FIREBOAT 8",              "base": "銅鑼灣／長洲泊位",   "size": "18m × 5m",  "role": "載客／支援滅火輪（24人）"},
    {"id": "FB10", "category": "fireboat",  "mmsi": "477995448", "name": "10號滅火輪",        "nameEn": "HKFSD FIREBOAT 10",             "base": "香港水域調配",       "size": "—",         "role": "消防滅火輪"},
    {"id": "FB11", "category": "fireboat",  "mmsi": "477996963", "name": "11號滅火輪",        "nameEn": "HKFSD FIREBOAT 11",             "base": "西貢／東部水域",     "size": "—",         "role": "搜救／滅火輪（Callsign FBT11）"},
    {"id": "FB12", "category": "fireboat",  "mmsi": "477997085", "name": "12號滅火輪",        "nameEn": "HKFSD FIREBOAT 12",             "base": "西貢／東部水域",     "size": "—",         "role": "東部水域滅火輪"},

    # ---- 指揮船 (Command Boats) ----
    {"id": "CB1",  "category": "command",   "mmsi": "477997076", "name": "指揮船一號",         "nameEn": "HKFSD COMMAND BOAT 1",          "base": "機場海上救援東局",   "size": "36m × 12m", "role": "機場海上救援指揮船（雙體高速）"},
    {"id": "CB2",  "category": "command",   "mmsi": "477997077", "name": "指揮船二號",         "nameEn": "HKFSD COMMAND BOAT 2",          "base": "機場海上救援西局",   "size": "36m × 12m", "role": "機場海上救援指揮船（雙體高速）"},
    {"id": "CB3",  "category": "command",   "mmsi": "477995978", "name": "指揮船三號",         "nameEn": "HKFSD COMMAND BOAT 3",          "base": "機場海上救援局",     "size": "—",         "role": "海上救援指揮船"},

    # ---- 潛水支援船及潛水支援快艇 (Diving Support) ----
    {"id": "DSV",  "category": "diving",    "mmsi": "477995389", "name": "潛水支援船 (DSV)",   "nameEn": "HKFSD DIVING SUPPORT VESSEL",   "base": "昂船洲潛水基地",     "size": "—",         "role": "潛水支援主力船（配減壓艙／水下搜救）"},
    {"id": "DIV2", "category": "diving",    "mmsi": "477996169", "name": "潛水支援快艇（二號）", "nameEn": "HKFSD DIVING 2",                "base": "昂船洲潛水基地",     "size": "15m × 5m",  "role": "高速潛水支援搜救快艇"},
    {"id": "DIV3", "category": "diving",    "mmsi": "477996170", "name": "潛水支援快艇（三號）", "nameEn": "HKFSD DIVING 3",                "base": "昂船洲潛水基地",     "size": "31噸雙MTU", "role": "高速潛水支援搜救快艇"},

    # ---- 消防快艇 (Speedboats & SAR Craft) ----
    {"id": "SB1",  "category": "speedboat", "mmsi": "477997166", "name": "快艇 1 號",          "nameEn": "HKFSD SPEEDBOAT 1",             "base": "機場海上救援局",     "size": "10m × 3m",  "role": "高速海上搜救快艇（HSC）"},
    {"id": "SB2",  "category": "speedboat", "mmsi": "477997167", "name": "快艇 2 號",          "nameEn": "HKFSD SPEEDBOAT 2",             "base": "機場海上救援局",     "size": "9m × 3m",   "role": "高速海上搜救快艇（HSC）"},
    {"id": "SB3",  "category": "speedboat", "mmsi": "477997168", "name": "快艇 3 號",          "nameEn": "HKFSD SPEEDBOAT 3",             "base": "香港水域調配",       "size": "9m × 3m",   "role": "高速海上搜救快艇（HSC）"},
    {"id": "SB4",  "category": "speedboat", "mmsi": "477997169", "name": "快艇 4 號",          "nameEn": "HKFSD SPEEDBOAT 4",             "base": "機場海上救援西局",   "size": "9m × 3m",   "role": "高速海上搜救快艇（HSC）"},
    {"id": "SB5",  "category": "speedboat", "mmsi": "477997170", "name": "快艇 5 號",          "nameEn": "HKFSD SPEEDBOAT 5",             "base": "香港水域調配",       "size": "9m × 3m",   "role": "高速海上搜救快艇（HSC）"},
    {"id": "SB6",  "category": "speedboat", "mmsi": "477997171", "name": "快艇 6 號",          "nameEn": "HKFSD SPEEDBOAT 6",             "base": "機場海上救援西局",   "size": "9m × 3m",   "role": "高速海上搜救快艇（HSC）"},
    {"id": "SB7",  "category": "speedboat", "mmsi": "477997172", "name": "快艇 7 號",          "nameEn": "HKFSD SPEEDBOAT 7",             "base": "機場海上救援局",     "size": "9m × 3m",   "role": "高速海上搜救快艇（HSC）"},
    {"id": "SB8",  "category": "speedboat", "mmsi": "477997173", "name": "快艇 8 號",          "nameEn": "HKFSD SPEEDBOAT 8",             "base": "昂船洲／九龍水域",   "size": "9m × 3m",   "role": "高速海上搜救快艇（HSC）"},
    {"id": "SB21", "category": "speedboat", "mmsi": "477995889", "name": "快艇 SB21",          "nameEn": "HKFSD SB21",                    "base": "維港／海上救援",     "size": "7m × 2m",   "role": "搜救支援快艇（SAR）"},
    {"id": "SB22", "category": "speedboat", "mmsi": "477996943", "name": "快艇 SB22",          "nameEn": "HKFSD SB22",                    "base": "昂船洲／海上救援",   "size": "10m × 4m",  "role": "搜救支援快艇（SAR）"},
]


def parse_ddm(s):
    m = re.search(r'(\d+)-([\d\.]+)\s*([NSEW])', s or "")
    if not m:
        return None
    val = float(m.group(1)) + float(m.group(2)) / 60.0
    if m.group(3) in ("S", "W"):
        val = -val
    return round(val, 6)


def extract_id(html, elem_id):
    m = re.search(rf'id="{re.escape(elem_id)}"[^>]*>([^<]*)<', html, re.I)
    return m.group(1).strip() if m else ""


def parse_num(s):
    m = re.search(r'[\d\.]+', s or "")
    return float(m.group(0)) if m else None


def fetch_vessel(v):
    url = f"https://www.shipfinder.com/ship/detail/mmsi/{v['mmsi']}"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/122.0 Safari/537.36"}
    )
    html = urllib.request.urlopen(req, timeout=14).read().decode("utf-8", errors="ignore")
    lat_s = extract_id(html, "ais-_lat")
    lon_s = extract_id(html, "ais-_lon")
    lat = parse_ddm(lat_s)
    lon = parse_ddm(lon_s)
    if lat is None or lon is None:
        m_pos = re.search(r'(\d+-[\d\.]+\s*[NS])\s*,\s*(\d+-[\d\.]+\s*[EW])', html)
        if m_pos:
            lat_s, lon_s = m_pos.group(1), m_pos.group(2)
            lat, lon = parse_ddm(lat_s), parse_ddm(lon_s)
    course_s = extract_id(html, "ais-course_f") or extract_id(html, "ais-_course")
    speed_s = extract_id(html, "ais-_sog") or extract_id(html, "ais-_speed")
    hdg_s = extract_id(html, "ais-heading_f") or extract_id(html, "ais-_heading")
    status_s = extract_id(html, "ais-shipStatus") or extract_id(html, "ais-_navstatus")
    upd_s = extract_id(html, "ais-_lastupdate") or extract_id(html, "ais-_update")
    if not upd_s:
        mu = re.search(r'reported at <span[^>]*>([\d\-: ]+)</span>', html, re.I)
        if mu:
            upd_s = mu.group(1).strip()
    if not status_s:
        ms = re.search(r'Status[：:]\s*</div>\s*<div[^>]*>([^<]+)<', html, re.I)
        if ms:
            status_s = ms.group(1).strip()
    callsign = extract_id(html, "ais-_callsign")
    if not callsign:
        mc = re.search(r'Call Sign[：:]\s*</div>\s*<div[^>]*>([^<]+)<', html, re.I)
        if mc:
            callsign = mc.group(1).strip()

    # Reject clearly bogus coordinates or inland GPS glitches outside Hong Kong / nearby SAR waters
    if lat is not None and lon is not None and not (21.85 <= lat <= 22.56 and 113.50 <= lon <= 114.85):
        lat = None
        lon = None

    return {
        "lat": lat,
        "lon": lon,
        "latDdm": lat_s if lat is not None else "",
        "lonDdm": lon_s if lon is not None else "",
        "course": parse_num(course_s),
        "speedKn": parse_num(speed_s),
        "heading": parse_num(hdg_s),
        "status": status_s.strip(),
        "callsign": callsign.strip(),
        "lastUpdate": upd_s.strip(),
        "sourceUrl": url,
        "marineTrafficUrl": f"https://www.marinetraffic.com/en/ais/home/mmsi:{v['mmsi']}/zoom:13",
    }


def process_one(v, prev_map):
    item = dict(v)
    try:
        ais = fetch_vessel(v)
        if ais["lat"] is not None:
            item.update(ais)
            item["aisOk"] = True
        elif v["mmsi"] in prev_map and prev_map[v["mmsi"]].get("lat") is not None:
            old = prev_map[v["mmsi"]]
            item.update({k: old.get(k) for k in ("lat","lon","latDdm","lonDdm","course","speedKn","heading","status","callsign","lastUpdate","sourceUrl","marineTrafficUrl")})
            item["aisOk"] = False
        else:
            item.update(ais)
            item["aisOk"] = False
    except Exception as e:
        if v["mmsi"] in prev_map and prev_map[v["mmsi"]].get("lat") is not None:
            old = prev_map[v["mmsi"]]
            item.update({k: old.get(k) for k in ("lat","lon","latDdm","lonDdm","course","speedKn","heading","status","callsign","lastUpdate","sourceUrl","marineTrafficUrl")})
        else:
            item.update({
                "lat": None,
                "lon": None,
                "sourceUrl": f"https://www.shipfinder.com/ship/detail/mmsi/{v['mmsi']}",
                "marineTrafficUrl": f"https://www.marinetraffic.com/en/ais/home/mmsi:{v['mmsi']}/zoom:13",
            })
        item["aisOk"] = False
        item["error"] = str(e)
    return item


def load_fleet():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    roster_path = os.path.join(root, "fleet_roster.json")
    if os.path.exists(roster_path):
        try:
            with open(roster_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            vessels = data.get("vessels")
            if isinstance(vessels, list) and len(vessels) >= 10:
                return vessels
        except Exception as e:
            print(f"WARN: failed to load fleet_roster.json ({e}); falling back to DEFAULT_FLEET")
    return DEFAULT_FLEET


def main():
    fleet = load_fleet()
    out_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vessels.json")
    prev_map = {}
    if os.path.exists(out_path):
        try:
            with open(out_path, "r", encoding="utf-8") as f:
                for pv in json.load(f).get("vessels", []):
                    prev_map[pv["mmsi"]] = pv
        except Exception:
            pass

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(lambda v: process_one(v, prev_map), fleet))

    live_count = sum(1 for item in results if item.get("lat") is not None)
    for item in results:
        print(f"{item['id']:4s} [{item['category']:9s}] {item['mmsi']} | lat={item.get('lat')} lon={item.get('lon')} | cog={item.get('course')} sog={item.get('speedKn')} | {item.get('lastUpdate','')}")

    hkt = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M HKT")
    payload = {
        "updatedHkt": hkt,
        "source": "ShipFinder / MarineTraffic AIS 公開船舶位置（每 30 分鐘自動更新）",
        "liveCount": live_count,
        "totalCount": len(results),
        "vessels": results,
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"SAVED {out_path} ({live_count}/{len(results)} live)")


if __name__ == "__main__":
    main()
