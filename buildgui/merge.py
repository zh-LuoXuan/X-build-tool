"""BootLoader + App 合并：定位产物、算地址、拼接、读回比较。纯逻辑，不碰硬件。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

# 新统一 boot 工程优先；保留旧工程名供已有登记使用。
BOOT_PRODUCT_IDS = ("botyard-hand-boot", "botyard-hand3-bootloader")
BOOT_BASE = 0x08000000
FILL = 0xFF

FALLBACK_APP_BASE = {
    "botyard-hand4-core": 0x08020000,
    "botyard-head": 0x08020000,
    "botyard-hand-d22-finger-v4": 0x08003000,
    "botyard-hand-d22-palm-v4": 0x08003000,
}

_MEMORY_RE = re.compile(
    r"FLASH\s*\([^)]*\)\s*:\s*ORIGIN\s*=\s*(0x[0-9A-Fa-f]+)\s*,"
    r"\s*LENGTH\s*=\s*(0x[0-9A-Fa-f]+|\d+\s*[KkMm]?)")
_VERSION_RE = re.compile(r"-v(\d+(?:\.\d+)*)\.bin$", re.IGNORECASE)


def parse_size(text: str) -> int:
    text = text.strip()
    match = re.match(r"^(0x[0-9A-Fa-f]+|\d+)\s*([KkMm]?)$", text)
    if not match:
        raise ValueError(f"无法解析大小：{text}")
    value = int(match.group(1), 0)
    suffix = match.group(2).lower()
    if suffix == "k":
        value *= 1024
    elif suffix == "m":
        value *= 1024 * 1024
    return value


def parse_flash_region(ld_path: Path) -> tuple[int, int] | None:
    try:
        text = Path(ld_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    match = _MEMORY_RE.search(text)
    if not match:
        return None
    try:
        return int(match.group(1), 0), parse_size(match.group(2))
    except ValueError:
        return None


def linker_for(product) -> Path | None:
    """找 app 的链接脚本（排除 bootloader 的 *_bl.ld）。"""
    root = Path(product.root)
    candidates = [path for path in root.rglob("*.ld")
                  if "build" not in path.parts and path.name.lower() != "cmakelists.txt"]
    candidates = [path for path in candidates if "_bl" not in path.name.lower()]
    candidates.sort(key=lambda path: (0 if "app" in path.name.lower() else 1,
                                      len(path.parts), str(path)))
    return candidates[0] if candidates else None


def app_region(product) -> tuple[int, int, Path | None]:
    """返回 (基址, 长度, 来源链接脚本)；读不到就用兜底表。"""
    ld = linker_for(product)
    if ld is not None:
        region = parse_flash_region(ld)
        if region is not None:
            return region[0], region[1], ld
    base = FALLBACK_APP_BASE.get(product.id)
    if base is None:
        raise ValueError(f"无法确定 {product.id} 的 app 基址")
    length = 0x10000
    return base, length, None


def app_bin_for(entry) -> Path | None:
    folder = Path(entry.binary_dir) / "bin"
    if not folder.is_dir():
        folder = Path(entry.binary_dir)
    bins = [path for path in folder.glob("*.bin")
            if not path.name.endswith(".metadata.bin")
            and not path.name.startswith("merged-")]
    if not bins:
        return None
    preferred = [path for path in bins if entry.variant in path.stem]
    pool = preferred or bins
    return max(pool, key=lambda path: path.stat().st_mtime)


def boot_preset_for(app_variant: str, boot_presets: list[str]) -> str | None:
    if app_variant in boot_presets:
        return app_variant
    if app_variant == "core":
        for candidate in ("ctrl-s2-core_h7", "ctrl-s1-core_h7"):
            if candidate in boot_presets:
                return candidate
    return None


def is_boot_product(product) -> bool:
    if getattr(product, "id", "") in BOOT_PRODUCT_IDS:
        return True
    # 工程/产品改名后也不用改代码：名字或目录里带 boot/bootloader 就认。
    labels = " ".join(str(getattr(product, name, "") or "")
                      for name in ("id", "display_name", "root")).lower()
    return "boot" in labels


def find_boot_product(products, app_variant: str | None = None,
                      app_product_id: str | None = None):
    """找合并用的 BootLoader 产品：新 boot 优先，并按 App 变体挑能配对的那一个。"""
    candidates = [product for product in products
                  if is_boot_product(product) and product.id != app_product_id]
    if app_variant:
        for product in candidates:
            presets = [entry.preset for entry in product.entries]
            if boot_preset_for(app_variant, presets):
                return product
    return candidates[0] if candidates else None


def boot_bin_for(boot_product, preset: str) -> tuple[Path | None, str | None]:
    folder = Path(boot_product.root) / "build" / preset / "bin"
    if not folder.is_dir():
        return None, None
    bins = [path for path in folder.glob("boot-*.bin")
            if not path.name.endswith(".metadata.bin")]
    if not bins:
        return None, None
    chosen = max(bins, key=lambda path: path.stat().st_mtime)
    match = _VERSION_RE.search(chosen.name)
    return chosen, (match.group(1) if match else None)


def merge_images(boot_data: bytes, app_data: bytes, app_base: int,
                 boot_base: int = BOOT_BASE) -> bytes:
    offset = app_base - boot_base
    if offset < 0:
        raise ValueError("app 基址早于 boot 基址")
    if len(boot_data) > offset:
        raise ValueError(f"boot 镜像 {len(boot_data)} 字节，超出 app 基址偏移 {offset}")
    return boot_data + bytes([FILL]) * (offset - len(boot_data)) + app_data


def validate(boot_data: bytes, app_data: bytes, app_base: int, app_end: int) -> list[str]:
    errors: list[str] = []
    if not boot_data:
        errors.append("boot 镜像为空")
    if not app_data:
        errors.append("app 镜像为空")
    if boot_data and len(boot_data) > app_base - BOOT_BASE:
        errors.append(f"boot 镜像 {len(boot_data)} 字节，超过 app 基址前的空间")
    if app_data and app_base + len(app_data) > app_end:
        errors.append(f"app 镜像超出 Flash 区域（{app_base + len(app_data):#x} > {app_end:#x}）")
    if app_base % 4:
        errors.append("app 基址没有 4 字节对齐")
    return errors


def merged_path(entry, artifact: str, boot_version: str | None) -> Path:
    suffix = f"-bl{boot_version}" if boot_version else ""
    return Path(entry.binary_dir) / "bin" / f"merged-{artifact}{suffix}.bin"


def compare_images(expected: bytes, actual: bytes) -> tuple[bool, int, int | None]:
    """返回 (一致, 不一致字节数, 首个不一致偏移)。"""
    count = 0
    first = None
    for index in range(min(len(expected), len(actual))):
        if expected[index] != actual[index]:
            count += 1
            if first is None:
                first = index
    if len(expected) != len(actual):
        count += abs(len(expected) - len(actual))
        if first is None:
            first = min(len(expected), len(actual))
    return count == 0, count, first


@dataclass
class MergePlan:
    product_id: str
    preset: str
    boot_preset: str
    app_bin: Path
    boot_bin: Path
    boot_version: str | None
    app_base: int
    app_end: int
    region_source: Path | None
    warnings: list[str] = field(default_factory=list)

    @property
    def artifact(self) -> str:
        return self.app_bin.stem

    @property
    def merged(self) -> Path:
        return merged_path(_EntryLike(self.app_bin.parent.parent), self.artifact,
                           self.boot_version)


class _EntryLike:
    """只给 merged_path 用的最小 entry 形状。"""

    def __init__(self, binary_dir: Path):
        self.binary_dir = binary_dir


def build_plan(product, entry, boot_product, boot_preset: str,
               app_base: int | None = None) -> MergePlan:
    base, length, source = app_region(product)
    app_end = base + length
    chosen_base = app_base if app_base is not None else base
    warnings: list[str] = []
    if source is None:
        warnings.append("没有读到链接脚本的 FLASH 区域，用了兜底地址")
    elif chosen_base != base:
        warnings.append(f"app 基址被手动改成 {chosen_base:#x}（链接脚本为 {base:#x}）")
    boot_bin, version = boot_bin_for(boot_product, boot_preset)
    if boot_bin is None:
        raise FileNotFoundError(f"boot 产物不存在：{boot_product.root / 'build' / boot_preset / 'bin'}")
    app_bin = app_bin_for(entry)
    if app_bin is None:
        raise FileNotFoundError(f"app 产物不存在：{entry.binary_dir / 'bin'}")
    return MergePlan(product_id=product.id, preset=entry.preset, boot_preset=boot_preset,
                     app_bin=app_bin, boot_bin=boot_bin, boot_version=version,
                     app_base=chosen_base, app_end=app_end, region_source=source,
                     warnings=warnings)


def build_merged(plan: MergePlan) -> tuple[bytes, list[str]]:
    boot_data = plan.boot_bin.read_bytes()
    app_data = plan.app_bin.read_bytes()
    errors = validate(boot_data, app_data, plan.app_base, plan.app_end)
    if errors:
        raise ValueError("；".join(errors))
    return merge_images(boot_data, app_data, plan.app_base), []
