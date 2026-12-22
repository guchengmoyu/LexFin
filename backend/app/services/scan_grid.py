"""Conservative single ruled table preview, in Paddle's upright coordinates."""
from bisect import bisect_right
import json
from loguru import logger


def _lines(mask, axis, threshold):
    import numpy as np
    indices = np.flatnonzero(np.count_nonzero(mask, axis=axis) > threshold)
    groups = np.split(indices, np.flatnonzero(np.diff(indices) > 2) + 1)
    return [int(round(g.mean())) for g in groups if g.size]


def scan_grid(image, cache):
    try:
        import cv2
        import numpy as np
        data = json.loads(cache.read_text(encoding="utf8"))
        if data.get("engine") != "paddle" or not data.get("boxes"):
            return None
        angle = data["angle"]
        if angle not in (0, 90, 180, 270):
            return None
        gray = np.rot90(np.asarray(image.convert("L")), angle // 90).copy()
        h, w = gray.shape
        bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
        vertical = cv2.morphologyEx(bw, cv2.MORPH_OPEN, np.ones((max(10,h//4),1),np.uint8))
        horiz = cv2.morphologyEx(bw, cv2.MORPH_OPEN, np.ones((1,max(15,w//100)),np.uint8))
        xs = _lines(vertical, 0, h*.3)
        ys = _lines(cv2.dilate(horiz, np.ones((15,1),np.uint8)), 1, w*.5)
        if not (3 <= len(xs) <= 32 and 3 <= len(ys) <= 150):
            return None
        if min(np.diff(xs)) < 20 or min(np.diff(ys)) < 20:
            return None
        rows = [[] for _ in ys[1:]]
        grid = {}
        for r,y in enumerate(ys[:-1]):
            for c,x in enumerate(xs[:-1]):
                band = horiz[max(0,y-8):y+9,x+8:xs[c+1]-8]
                if r and (band.max(axis=0)>0).mean() < .5:
                    cell = grid[r-1,c]
                    cell["rowspan"] += 1
                else:
                    cell = {"text":"", "rowspan":1}
                    rows[r].append(cell)
                grid[r,c] = cell
        hits = 0
        for box,text in sorted(zip(data["boxes"],data["paragraphs"],strict=True),key=lambda b:(b[0][1],b[0][0])):
            x,y,x2,y2 = box
            key = (bisect_right(ys,(y+y2)/2)-1, bisect_right(xs,(x+x2)/2)-1)
            if key in grid:
                grid[key]["text"] += text
                hits += 1
        if hits >= 4:
            return {"rows":rows, "columns":len(xs)-1, "clockwise":(-angle)%360}
    except Exception as exc:
        logger.warning("Table preview skipped: {}",type(exc).__name__)
    return None
