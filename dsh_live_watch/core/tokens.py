"""tokens.py — 宿主图像 token 估算（移植自 dsh-see-now 的口径，MIT）。

计费不是像素的线性函数：
  - 14px patch 向上对齐，每轴 3:1 降采样 → 一个 token 格 = 42×42 px
  - tokens = rows * (cols + 1) + 2
  - 小于 544×544 的图按该面积计费（小图不便宜）
  - 单图上限 1024
所以画布尺寸要按台阶选，不能靠"像素÷1650"估。
"""

PATCH = 14
DOWNSAMPLE = 3
CELL = PATCH * DOWNSAMPLE          # 42
TOKEN_CAP = 1024
UPSCALE_AREA = 544 * 544


def _ceil_div(a: int, b: int) -> int:
    return -(-a // b)


def _grid_cells(padded: int) -> int:
    return _ceil_div(padded // PATCH, DOWNSAMPLE)


def _grid_tokens(rows: int, cols: int) -> int:
    return rows * (cols + 1) + 2


def _project(w: int, h: int, cap: int):
    padded_w = _ceil_div(w, PATCH) * PATCH
    padded_h = _ceil_div(h, PATCH) * PATCH
    tw = _grid_tokens(_grid_cells(padded_h), _grid_cells(padded_w))
    if tw <= cap:
        return w, h, tw
    aspect = h / w
    ideal_w = ((cap - 2) / aspect + 0.25) ** 0.5 - 0.5
    solved_w = int(ideal_w)
    solved_h = int(ideal_w * aspect)
    if solved_w < 1:
        solved_w, solved_h = 1, (cap - 2) // 2
    elif solved_h < 1:
        solved_h, solved_w = 1, (cap - 2) // 2 - 1
    scale = min(solved_w * CELL / w, solved_h * CELL / h)
    bw = int(w * scale / PATCH) * PATCH
    bh = int(h * scale / PATCH) * PATCH
    return bw, bh, _grid_tokens(_grid_cells(bh), _grid_cells(bw))


def image_tokens(w: int, h: int) -> int:
    w, h = int(round(w)), int(round(h))
    if w <= 0 or h <= 0:
        return 0
    if w * h < UPSCALE_AREA:
        s = (UPSCALE_AREA / (w * h)) ** 0.5
        w, h = max(1, int(w * s)), max(1, int(h * s))
    cur = _project(w, h, TOKEN_CAP)
    for _ in range(10):
        nxt = _project(cur[0], cur[1], TOKEN_CAP)
        if nxt == cur:
            return cur[2]
        cur = nxt
    return cur[2]


def align_grid(cols: int, rows: int, cell_w: int, seam: int = 1, aspect: float = 9 / 16, max_shrink: float = 0.03):
    """网格按 token 台阶对齐：同样的观感，少付一整行/一整列。"""

    def width(c):
        return cols * c + (cols + 1) * seam

    def cell_h(c):
        return max(2, int(round(c * aspect / 2)) * 2)

    def height(c):
        return rows * cell_h(c) + (rows + 1) * seam

    base_w, base_h = width(cell_w), height(cell_w)
    base_tokens = image_tokens(base_w, base_h)
    best = dict(cell_w=cell_w, cell_h=cell_h(cell_w), width=base_w, height=base_h,
                tokens=base_tokens, saved=0)

    for c in range(cell_w - 1, max(1, int(cell_w * (1 - max_shrink))) - 1, -1):
        w, h = width(c), height(c)
        t = image_tokens(w, h)
        if t < best["tokens"]:
            best = dict(cell_w=c, cell_h=cell_h(c), width=w, height=h, tokens=t,
                        saved=base_tokens - t)

    ch = cell_h(cell_w)
    for d in (1, 2, 3):
        h = rows * (ch - d) + (rows + 1) * seam
        t = image_tokens(base_w, h)
        if t < best["tokens"]:
            best = dict(cell_w=cell_w, cell_h=ch - d, width=base_w, height=h, tokens=t,
                        saved=base_tokens - t)
    return best
