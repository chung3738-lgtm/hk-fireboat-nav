#!/usr/bin/env python3
import base64
import concurrent.futures
import heapq
import io
import json
import math
import urllib.request
from collections import deque
from PIL import Image, ImageDraw

LAT_MIN, LAT_MAX = 22.12, 22.56
LON_MIN, LON_MAX = 113.80, 114.48
ROWS, COLS = 360, 520  # ~135m x 135m cells covering ALL Hong Kong waters
ZOOM = 12

FAIRWAY_ZH = {
    "Ma Wan Fairway": "馬灣航道",
    "Kap Shui Mun Fairway": "汲水門航道",
    "Castle Peak Fairway": "青山航道",
    "Urmston Road Fairway": "龍鼓水道航道",
    "Yau Ma Tei Fairway": "油麻地航道",
    "Western Fairway": "西航道",
    "Southern Fairway": "南航道",
    "Northern Fairway": "北航道",
    "Hung Hom Fairway": "紅磡航道",
    "Eastern Fairway": "東航道",
    "Central Fairway": "中航道",
    "Ha Pang Fairway": "下棚航道",
    "North Green Island Fairway": "青洲北航道",
    "West Lamma Fairway": "西博寮海峽航道",
    "South Shek Kwu Chau Fairway": "石鼓洲南航道",
    "Soko Fairway": "索罟航道",
    "East Lamma Channel Traffic Separation Scheme": "東博寮海峽分道航行制",
    "Tathong Channel Traffic Separation Scheme": "藍塘海峽分道航行制",
    "Recommended Traffic Separation Scheme": "建議分道航行制",
}

def deg2tile_f(lat, lon, z):
    n = 2 ** z
    xf = (lon + 180.0) / 360.0 * n
    lr = math.radians(lat)
    yf = (1.0 - math.asinh(math.tan(lr)) / math.pi) / 2.0 * n
    return xf, yf

x0_f, y1_f = deg2tile_f(LAT_MIN, LON_MIN, ZOOM)
x1_f, y0_f = deg2tile_f(LAT_MAX, LON_MAX, ZOOM)
tx0, tx1 = int(math.floor(x0_f)), int(math.floor(x1_f))
ty0, ty1 = int(math.floor(y0_f)), int(math.floor(y1_f))
print(f"Downloading z={ZOOM} LandsD tiles: x={tx0}..{tx1} ({tx1-tx0+1}), y={ty0}..{ty1} ({ty1-ty0+1}) = {(tx1-tx0+1)*(ty1-ty0+1)} tiles")

def fetch_tile(args):
    tx, ty = args
    url = f"https://mapapi.hkmapservice.gov.hk/gs/api/v1.0.0/xyz/basemap/WGS84/{ZOOM}/{tx}/{ty}.png"
    req = urllib.request.Request(url, headers={"User-Agent": "HKFireboatNav/1.0"})
    try:
        raw = urllib.request.urlopen(req, timeout=15).read()
        return tx, ty, Image.open(io.BytesIO(raw)).convert("RGB")
    except Exception as e:
        # Fallback to Esri topo if outside HK tile extent
        u2 = f"https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{ZOOM}/{ty}/{tx}"
        raw = urllib.request.urlopen(urllib.request.Request(u2, headers={"User-Agent": "HKFireboatNav/1.0"}), timeout=15).read()
        return tx, ty, Image.open(io.BytesIO(raw)).convert("RGB")

W = (tx1 - tx0 + 1) * 256
H = (ty1 - ty0 + 1) * 256
mosaic = Image.new("RGB", (W, H), (204, 237, 255))

coords = [(tx, ty) for tx in range(tx0, tx1 + 1) for ty in range(ty0, ty1 + 1)]
with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
    for tx, ty, im in ex.map(fetch_tile, coords):
        mosaic.paste(im, ((tx - tx0) * 256, (ty - ty0) * 256))

px = mosaic.load()

# Step 1: Classify raw water pixels on mosaic
water_hi = bytearray(W * H)
road_hi = bytearray(W * H)
for yy in range(H):
    row_off = yy * W
    for xx in range(W):
        r, g, b = px[xx, yy]
        # HK LandsD / Esri ocean blue (including coastal depth gradient cyan-blue)
        if b >= 230 and (b - r) >= 32 and (g - r) >= 12:
            water_hi[row_off + xx] = 1
        # Bridge / tunnel lines over sea (bright highway orange/yellow, white road casing, grey rail/tunnel)
        elif (r >= 210 and g >= 145 and b <= 110) or (abs(r - g) <= 15 and abs(g - b) <= 22 and 125 <= r <= 235) or (r >= 245 and g >= 245 and b >= 245):
            road_hi[row_off + xx] = 1

# Step 2: Erase thin bridge/tunnel road strokes that have ocean on both sides (<= 9px across)
cleared_bridges = 0
for yy in range(9, H - 9):
    row_off = yy * W
    for xx in range(9, W - 9):
        if road_hi[row_off + xx]:
            # Check opposite pairs within 9px
            ok = False
            for d in (3, 6, 9):
                if (water_hi[row_off + xx - d] and water_hi[row_off + xx + d]) or \
                   (water_hi[(yy - d) * W + xx] and water_hi[(yy + d) * W + xx]) or \
                   (water_hi[(yy - d) * W + xx - d] and water_hi[(yy + d) * W + xx + d]) or \
                   (water_hi[(yy - d) * W + xx + d] and water_hi[(yy + d) * W + xx - d]):
                    ok = True
                    break
            if ok:
                water_hi[row_off + xx] = 1
                cleared_bridges += 1
print(f"Cleared bridge/tunnel pixels over water: {cleared_bridges}")

# Step 3: Rasterize official Marine Department Principal Fairways onto ROWS x COLS grid
fw_geojson = json.load(open("/tmp/hk_fairways.geojson"))
fw_img = Image.new("L", (COLS, ROWS), 0)
fw_draw = ImageDraw.Draw(fw_img)

def latlon_to_rc_f(lat, lon):
    c = (lon - LON_MIN) / (LON_MAX - LON_MIN) * COLS
    r = (LAT_MAX - lat) / (LAT_MAX - LAT_MIN) * ROWS
    return c, r

fairways_export = []
for feat in fw_geojson.get("features", []):
    props = feat.get("properties", {})
    name_en = props.get("OBJNAM", "")
    name_zh = FAIRWAY_ZH.get(name_en, name_en)
    geom = feat.get("geometry", {})
    gtype = geom.get("type")
    polys = geom["coordinates"] if gtype == "MultiPolygon" else [geom["coordinates"]]
    simple_rings = []
    for poly in polys:
        outer = poly[0]
        pts = [latlon_to_rc_f(lat, lon) for lon, lat in outer]
        if len(pts) >= 3:
            fw_draw.polygon(pts, fill=1)
        # Export simplified ring (round to 4 decimals, stride if huge)
        step = max(1, len(outer) // 40)
        ring = [[round(lat, 4), round(lon, 4)] for lon, lat in outer[::step]]
        if len(ring) >= 3:
            simple_rings.append(ring)
    fairways_export.append({"en": name_en, "zh": name_zh, "rings": simple_rings})

fw_px = fw_img.load()

# Step 4: Downsample hi-res water mosaic to ROWS x COLS grid
grid = [[0] * COLS for _ in range(ROWS)]
for r in range(ROWS):
    lat_top = LAT_MAX - (r / ROWS) * (LAT_MAX - LAT_MIN)
    lat_bot = LAT_MAX - ((r + 1) / ROWS) * (LAT_MAX - LAT_MIN)
    lat_mid = (lat_top + lat_bot) / 2.0
    for c in range(COLS):
        lon_mid = LON_MIN + ((c + 0.5) / COLS) * (LON_MAX - LON_MIN)
        xf, yf = deg2tile_f(lat_mid, lon_mid, ZOOM)
        mx = int((xf - tx0) * 256)
        my = int((yf - ty0) * 256)
        # Sample 3x3 subpixels around cell center
        w_cnt = 0
        tot = 0
        for dy in (-1, 0, 1):
            ny = my + dy
            if 0 <= ny < H:
                off = ny * W
                for dx in (-1, 0, 1):
                    nx = mx + dx
                    if 0 <= nx < W:
                        tot += 1
                        w_cnt += water_hi[off + nx]
        is_fw = fw_px[c, r] == 1
        # Official fairway guarantees channel navigability (e.g. under Tsing Ma / Stonecutters)
        if is_fw and w_cnt >= 2:
            grid[r][c] = 3
        elif tot > 0 and w_cnt >= 5:
            grid[r][c] = 2

# Step 5: Flood-fill from open South China Sea so inland reservoirs are marked 0 (land)
seed_c, seed_r = int((114.15 - LON_MIN) / (LON_MAX - LON_MIN) * COLS), int((LAT_MAX - 22.15) / (LAT_MAX - LAT_MIN) * ROWS)
assert grid[seed_r][seed_c] >= 2, f"Seed not water: {seed_r},{seed_c}"
vis = [[False] * COLS for _ in range(ROWS)]
q = deque([(seed_r, seed_c)])
vis[seed_r][seed_c] = True
sea_cells = 0
while q:
    r, c = q.popleft()
    sea_cells += 1
    for dr, dc in ((-1,0),(1,0),(0,-1),(0,1)):
        nr, nc = r + dr, c + dc
        if 0 <= nr < ROWS and 0 <= nc < COLS and not vis[nr][nc] and grid[nr][nc] > 0:
            vis[nr][nc] = True
            q.append((nr, nc))

removed_inland = 0
for r in range(ROWS):
    for c in range(COLS):
        if grid[r][c] > 0 and not vis[r][c]:
            grid[r][c] = 0
            removed_inland += 1
print(f"Connected sea cells: {sea_cells}, removed inland water (reservoirs): {removed_inland}")

# Step 6: Mark 1-cell nearshore buffer (state 1) for non-fairway cells directly touching land
# (Keeps boats safely off shorelines & rocks unless entering/leaving pier)
nearshore = 0
buf = [row[:] for row in grid]
for r in range(ROWS):
    for c in range(COLS):
        if grid[r][c] == 2:
            touches_land = False
            for dr in (-1, 0, 1):
                for dc in (-1, 0, 1):
                    nr, nc = r + dr, c + dc
                    if 0 <= nr < ROWS and 0 <= nc < COLS and grid[nr][nc] == 0:
                        touches_land = True
                        break
                if touches_land:
                    break
            if touches_land:
                buf[r][c] = 1
                nearshore += 1
grid = buf
fw_cells = sum(1 for r in range(ROWS) for c in range(COLS) if grid[r][c] == 3)
print(f"Cell stats: land={ROWS*COLS-sea_cells}, nearshore(1)={nearshore}, open(2)={sea_cells-nearshore-fw_cells}, fairway(3)={fw_cells}")

# Step 7: Pack 4 cells per byte (2 bits/cell) -> Base64 compact JSON
flat = bytearray()
cur_b = 0
shift = 0
for r in range(ROWS):
    for c in range(COLS):
        cur_b |= (grid[r][c] & 3) << shift
        shift += 2
        if shift == 8:
            flat.append(cur_b)
            cur_b = 0
            shift = 0
if shift:
    flat.append(cur_b)

out_grid = {
    "latMin": LAT_MIN,
    "latMax": LAT_MAX,
    "lonMin": LON_MIN,
    "lonMax": LON_MAX,
    "rows": ROWS,
    "cols": COLS,
    "b64": base64.b64encode(bytes(flat)).decode("ascii"),
}
open("/home/antigravity/hk-fireboat-nav/sea_grid.json", "w").write(json.dumps(out_grid, separators=(",", ":")))
open("/home/antigravity/hk-fireboat-nav/fairways.json", "w", encoding="utf-8").write(json.dumps({"fairways": fairways_export}, ensure_ascii=False, separators=(",", ":")))
print(f"Saved sea_grid.json ({len(json.dumps(out_grid, separators=(',',':')))} bytes) & fairways.json ({len(fairways_export)} fairways)")

# Step 8: Test A* routing on 6 realistic HK fireboat missions & render verification preview!
def rc_to_latlon(r, c):
    lat = LAT_MAX - ((r + 0.5) / ROWS) * (LAT_MAX - LAT_MIN)
    lon = LON_MIN + ((c + 0.5) / COLS) * (LON_MAX - LON_MIN)
    return lat, lon

def snap_sea(lat, lon):
    c0 = max(0, min(COLS - 1, int((lon - LON_MIN) / (LON_MAX - LON_MIN) * COLS)))
    r0 = max(0, min(ROWS - 1, int((LAT_MAX - lat) / (LAT_MAX - LAT_MIN) * ROWS)))
    if grid[r0][c0] > 0:
        return r0, c0
    for rad in range(1, 35):
        best = None
        best_d = 1e9
        for dr in range(-rad, rad + 1):
            for dc in range(-rad, rad + 1):
                if abs(dr) != rad and abs(dc) != rad:
                    continue
                nr, nc = r0 + dr, c0 + dc
                if 0 <= nr < ROWS and 0 <= nc < COLS and grid[nr][nc] > 0:
                    d = dr*dr + dc*dc - (0.3 if grid[nr][nc] >= 2 else 0)
                    if d < best_d:
                        best_d = d
                        best = (nr, nc)
        if best:
            return best
    return r0, c0

COST_MUL = {0: 1e9, 1: 3.2, 2: 1.32, 3: 1.0}
DIRS = [(-1,0,1.0),(1,0,1.0),(0,-1,1.0),(0,1,1.0),(-1,-1,1.4142),(-1,1,1.4142),(1,-1,1.4142),(1,1,1.4142)]

def astar(s_lat, s_lon, t_lat, t_lon):
    sr, sc = snap_sea(s_lat, s_lon)
    tr, tc = snap_sea(t_lat, t_lon)
    g = [1e18] * (ROWS * COLS)
    prev = [-1] * (ROWS * COLS)
    start_id = sr * COLS + sc
    goal_id = tr * COLS + tc
    g[start_id] = 0.0
    pq = [(math.hypot(tr - sr, tc - sc), start_id)]
    while pq:
        f, u = heapq.heappop(pq)
        if u == goal_id:
            break
        r, c = divmod(u, COLS)
        gu = g[u]
        for dr, dc, step in DIRS:
            nr, nc = r + dr, c + dc
            if not (0 <= nr < ROWS and 0 <= nc < COLS):
                continue
            cell = grid[nr][nc]
            if cell == 0:
                continue
            if dr != 0 and dc != 0 and (grid[r + dr][c] == 0 or grid[r][c + dc] == 0):
                continue
            v = nr * COLS + nc
            ng = gu + step * COST_MUL[cell]
            if ng < g[v]:
                g[v] = ng
                prev[v] = u
                heapq.heappush(pq, (ng + math.hypot(tr - nr, tc - nc), v))
    if prev[goal_id] == -1 and goal_id != start_id:
        return []
    path = []
    cur = goal_id
    while cur != -1:
        path.append(divmod(cur, COLS))
        cur = prev[cur]
    path.reverse()
    return path

preview = Image.new("RGB", (COLS, ROWS))
pp = preview.load()
COLORS = {0: (40, 48, 56), 1: (18, 55, 88), 2: (12, 34, 62), 3: (20, 86, 128)}
for r in range(ROWS):
    for c in range(COLS):
        pp[c, r] = COLORS[grid[r][c]]

draw = ImageDraw.Draw(preview)
missions = [
    ("Central->South Lamma 1008A", 22.2889, 114.1557, 22.1708, 114.1375, (251, 191, 36)),
    ("Central->Sai Kung 2316", 22.2889, 114.1557, 22.3800, 114.2750, (74, 222, 128)),
    ("Central->Tuen Mun 2157", 22.2889, 114.1557, 22.3588, 113.9520, (56, 189, 248)),
    ("Central->Aberdeen 1408", 22.2889, 114.1557, 22.2440, 114.1480, (244, 114, 182)),
    ("Central->Tolo Harbour 2615", 22.2889, 114.1557, 22.4450, 114.2300, (192, 132, 252)),
]
for name, sla, slo, tla, tlo, col in missions:
    p = astar(sla, slo, tla, tlo)
    fw_pct = sum(1 for r, c in p if grid[r][c] == 3) / max(1, len(p)) * 100
    print(f"ROUTE {name}: steps={len(p)}, fairway_usage={fw_pct:.1f}%")
    if len(p) >= 2:
        draw.line([(c, r) for r, c in p], fill=col, width=2)

preview.save("/tmp/hk_sea_grid_preview.png")
print("Saved preview to /tmp/hk_sea_grid_preview.png")
