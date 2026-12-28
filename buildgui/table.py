"""统一表格外观：列间竖线、隔行底色、可拖拽的表头分隔。"""
from __future__ import annotations

SEP = "│"
SEP_WIDTH = 20


def with_separators(columns: list[tuple[str, str, int, str]]) -> list[tuple[str, str, int, str]]:
    result: list[tuple[str, str, int, str]] = []
    for index, (key, title, width, anchor) in enumerate(columns):
        if index:
            result.append((f"sep{index}", SEP, SEP_WIDTH, "center"))
        result.append((key, title, width, anchor))
    return result


def setup(tree, columns: list[tuple[str, str, int, str]], stretch_key: str | None = None) -> None:
    tree.configure(columns=[item[0] for item in columns])
    if stretch_key is None:
        stretch_key = next((item[0] for item in reversed(columns)
                            if not item[0].startswith("sep")), None)
    for key, title, width, anchor in columns:
        if key.startswith("sep"):
            tree.heading(key, text=SEP)
            tree.column(key, width=width, anchor="center", stretch=False)
        else:
            tree.heading(key, text=title, anchor=anchor)
            tree.column(key, width=width, anchor=anchor,
                        stretch=(key == stretch_key))
    tree.tag_configure("alt", background="#f3f6fb")


def row_values(values) -> tuple:
    result: list[str] = []
    for index, value in enumerate(values):
        if index:
            result.append(SEP)
        result.append(str(value))
    return tuple(result)


def insert(tree, iid: str, values, index: int, **kwargs) -> str:
    return tree.insert("", "end", iid=iid, values=row_values(values),
                       tags=("alt",) if index % 2 else (), **kwargs)


def enable_resize(tree, columns: list[tuple[str, str, int, str]]) -> None:
    """表头竖线左右 8px 都可作为拖动抓手，调整竖线左侧的列（边界才跟着走）。"""
    tree._tbl_resizing = None  # type: ignore[attr-defined]

    def handles() -> list[tuple[str, int]]:
        position = 0
        last_real: str | None = None
        result: list[tuple[str, int]] = []
        for key, _title, _width, _anchor in columns:
            width = tree.column(key, "width")
            if key.startswith("sep"):
                if last_real is not None:
                    result.append((last_real, position + width // 2))
            else:
                last_real = key
            position += width
        return result

    def press(event):
        position = tree.identify_region(event.x, event.y)
        if position not in ("heading", "separator"):
            return None
        for target, handle in handles():
            if abs(event.x - handle) <= 8:
                tree._tbl_resizing = (target, event.x, tree.column(target, "width"))  # type: ignore[attr-defined]
                tree.configure(cursor="sb_h_double_arrow")
                return "break"
        return None

    def hover(event):
        if getattr(tree, "_tbl_resizing", None) is not None:
            return None
        near = False
        if tree.identify_region(event.x, event.y) == "heading":
            near = any(abs(event.x - handle) <= 8 for _target, handle in handles())
        # 离开表头边界（移到表头其它位置、数据区或空白处）都要恢复普通指针
        tree.configure(cursor="sb_h_double_arrow" if near else "")
        return None

    def leave(_event):
        if getattr(tree, "_tbl_resizing", None) is None:
            tree.configure(cursor="")
        return None

    def motion(event):
        resizing = getattr(tree, "_tbl_resizing", None)
        if resizing is None:
            return None
        target, start_x, start_width = resizing
        tree.column(target, width=max(30, start_width + event.x - start_x))
        return "break"

    def release(_event):
        if getattr(tree, "_tbl_resizing", None) is not None:
            tree._tbl_resizing = None  # type: ignore[attr-defined]
            tree.configure(cursor="")
            return "break"
        return None

    tree.bind("<ButtonPress-1>", press)
    tree.bind("<Motion>", hover)
    tree.bind("<Leave>", leave)
    tree.bind("<B1-Motion>", motion)
    tree.bind("<ButtonRelease-1>", release)


