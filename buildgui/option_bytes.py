"""STM32 选项字节（option bytes）读取 / 修改支持。

实现方式：
    复用工程当前 OpenOCD 配置与探针参数，通过 OpenOCD 0.12 的 flash 驱动命令操作：
      - STM32G0 / G4（stm32l4x 驱动）：stm32l4x option_read / option_write / option_load
      - STM32H7（stm32h7x 驱动）：stm32h7x option_read / option_write，写入后 reset run

安全要点：
    - 读取前不改任何硬件状态；写入必须由调用方确认，且先备份当前值；
    - 所有寄存器写入都按 write_mask 掩码，只改可编程字段，保留只读/保留位；
    - RDP Level 2（0xCC）永久不可恢复、RDP Level 1 降到 Level 0 会触发全片擦除，
      风险在字段定义里用 risk=rdp 标出，由前端二次确认、后端复核。
    - 当前支持的产品目标：target/stm32g0x.cfg、target/stm32g4x.cfg、target/stm32h7x.cfg。
"""
from __future__ import annotations

import re
from typing import Any

# OpenOCD 输出的 option_read 行：
#   Option Register: <0x40022020> = 0xffeff8aa
_OPTION_LINE = re.compile(
    r"Option Register:\s*<0x([0-9a-fA-F]+)>\s*=\s*0x([0-9a-fA-F]+)")
# xPack OpenOCD 0.12.0-7 的 stm32l4x option_read 实际只打印裸值（每行一个 0x...），
# 与上游文档/部分发行版打印 "Option Register: <addr> = value" 不同，必须两种都兼容。
_PLAIN_HEX_LINE = re.compile(r"^0x[0-9a-fA-F]{1,8}$")
_ERROR_LINE = re.compile(r"(Error:|error:|Cannot|failed)", re.IGNORECASE)
_DEVICE_ID = re.compile(r"device idcode\s*=\s*0x([0-9a-fA-F]+)\s*\(([^)]*)\)")
_RDP_INFO = re.compile(r"RDP level\s+(\d+)\s*\(0x([0-9a-fA-F]+)\)", re.IGNORECASE)
_FLASH_SIZE = re.compile(r"flash size\s*=\s*(\d+)\s*KiB", re.IGNORECASE)
_FLASH_MODE = re.compile(r"flash mode\s*:\s*([A-Za-z0-9_-]+)", re.IGNORECASE)

# G4 的单 Bank 型号（如 G431）没有 Bank2 选项寄存器；OpenOCD 对保留地址会返回
# 0xFFFFFFFF 等无意义值，标记为不可用并在界面隐藏，避免误改。
_SINGLE_BANK_HIDE = {"PCROP2SR", "PCROP2ER", "WRP2AR", "WRP2BR", "SEC2R"}


def _field(key: str, shift: int, width: int, kind: str, label_key: str,
           desc_key: str = "", *, options: list[dict] | None = None,
           risk: str = "") -> dict[str, Any]:
    """构造单个位域定义；mask 按位移动到最终位置，便于直接和寄存器值按位运算。"""
    mask = ((1 << width) - 1) << shift
    field: dict[str, Any] = {
        "key": key,
        "shift": shift,
        "width": width,
        "mask": mask,
        "kind": kind,
        "label_key": label_key,
    }
    if desc_key:
        field["desc_key"] = desc_key
    if options is not None:
        field["options"] = options
    if risk:
        field["risk"] = risk
    return field


def _enum_option(value: int, label_key: str) -> dict[str, Any]:
    return {"value": value, "label_key": label_key}


def _fields_mask(fields: list[dict[str, Any]]) -> int:
    mask = 0
    for field in fields:
        mask |= int(field["mask"])
    return mask


def _rdp_field(shift: int, level1_value: int) -> dict[str, Any]:
    """RDP 字段：G4/G0 的 Level1=0xBB，H7 的 Level1=0x55，Level0/2 都是 0xAA/0xCC。"""
    return _field(
        "RDP", shift, 8, "enum", "option.field.RDP", "option.desc.RDP",
        options=[
            _enum_option(0xAA, "option.rdp.level0"),
            _enum_option(level1_value, "option.rdp.level1"),
            _enum_option(0xCC, "option.rdp.level2"),
        ],
        risk="rdp",
    )


# ---------------------------------------------------------------- 寄存器定义

def _g4_registers() -> list[dict[str, Any]]:
    optr_fields = [
        _rdp_field(0, 0xBB),
        _field("BOR_LEV", 8, 3, "enum", "option.field.BOR_LEV",
               "option.desc.BOR_LEV", options=[
                   _enum_option(0, "option.bor_g4.level0"),
                   _enum_option(1, "option.bor_g4.level1"),
                   _enum_option(2, "option.bor_g4.level2"),
                   _enum_option(3, "option.bor_g4.level3"),
                   _enum_option(4, "option.bor_g4.level4"),
               ]),
        _field("nRST_STOP", 12, 1, "bool", "option.field.nRST_STOP",
               "option.desc.nRST_STOP"),
        _field("nRST_STDBY", 13, 1, "bool", "option.field.nRST_STDBY",
               "option.desc.nRST_STDBY"),
        _field("nRST_SHDW", 14, 1, "bool", "option.field.nRST_SHDW",
               "option.desc.nRST_SHDW"),
        _field("IWDG_SW", 16, 1, "bool", "option.field.IWDG_SW",
               "option.desc.IWDG_SW"),
        _field("IWDG_STOP", 17, 1, "bool", "option.field.IWDG_STOP",
               "option.desc.IWDG_STOP"),
        _field("IWDG_STDBY", 18, 1, "bool", "option.field.IWDG_STDBY",
               "option.desc.IWDG_STDBY"),
        _field("WWDG_SW", 19, 1, "bool", "option.field.WWDG_SW",
               "option.desc.WWDG_SW"),
        _field("BFB2", 20, 1, "bool", "option.field.BFB2",
               "option.desc.BFB2"),
        _field("DBANK", 22, 1, "bool", "option.field.DBANK",
               "option.desc.DBANK"),
        _field("nBOOT1", 23, 1, "bool", "option.field.nBOOT1",
               "option.desc.nBOOT1"),
        _field("SRAM_PE", 24, 1, "bool", "option.field.SRAM_PE",
               "option.desc.SRAM_PE"),
        _field("CCMSRAM_RST", 25, 1, "bool", "option.field.CCMSRAM_RST",
               "option.desc.CCMSRAM_RST"),
        _field("nSWBOOT0", 26, 1, "bool", "option.field.nSWBOOT0",
               "option.desc.nSWBOOT0"),
        _field("nBOOT0", 27, 1, "bool", "option.field.nBOOT0",
               "option.desc.nBOOT0"),
        _field("NRST_MODE", 28, 2, "uint", "option.field.NRST_MODE",
               "option.desc.NRST_MODE"),
        _field("IRHEN", 30, 1, "bool", "option.field.IRHEN",
               "option.desc.IRHEN"),
    ]
    return [
        {
            "key": "OPTR", "name": "FLASH_OPTR",
            "read_offset": 0x20, "write_offset": 0x20,
            "label_key": "option.reg.OPTR", "note_key": "option.note.OPTR",
            "fields": optr_fields, "write_mask": _fields_mask(optr_fields),
        },
        *[
            {
                "key": key, "name": name,
                "read_offset": offset, "write_offset": offset,
                "label_key": f"option.reg.{key}",
                "note_key": f"option.note.{key}",
                "fields": [], "write_mask": 0xFFFFFFFF,
            }
            for key, name, offset in (
                ("PCROP1SR", "FLASH_PCROP1SR", 0x24),
                ("PCROP1ER", "FLASH_PCROP1ER", 0x28),
                ("WRP1AR", "FLASH_WRP1AR", 0x2C),
                ("WRP1BR", "FLASH_WRP1BR", 0x30),
                ("PCROP2SR", "FLASH_PCROP2SR", 0x44),
                ("PCROP2ER", "FLASH_PCROP2ER", 0x48),
                ("WRP2AR", "FLASH_WRP2AR", 0x4C),
                ("WRP2BR", "FLASH_WRP2BR", 0x50),
                ("SEC1R", "FLASH_SEC1R", 0x70),
                ("SEC2R", "FLASH_SEC2R", 0x74),
            )
        ],
    ]


def _g0_registers() -> list[dict[str, Any]]:
    optr_fields = [
        _rdp_field(0, 0xBB),
        _field("BOR_EN", 8, 1, "bool", "option.field.BOR_EN",
               "option.desc.BOR_EN"),
        _field("BORR_LEV", 9, 2, "enum", "option.field.BORR_LEV",
               "option.desc.BORR_LEV", options=[
                   _enum_option(0, "option.bor_g0.rise0"),
                   _enum_option(1, "option.bor_g0.rise1"),
                   _enum_option(2, "option.bor_g0.rise2"),
                   _enum_option(3, "option.bor_g0.rise3"),
               ]),
        _field("BORF_LEV", 11, 2, "enum", "option.field.BORF_LEV",
               "option.desc.BORF_LEV", options=[
                   _enum_option(0, "option.bor_g0.fall0"),
                   _enum_option(1, "option.bor_g0.fall1"),
                   _enum_option(2, "option.bor_g0.fall2"),
                   _enum_option(3, "option.bor_g0.fall3"),
               ]),
        _field("nRST_STOP", 13, 1, "bool", "option.field.nRST_STOP",
               "option.desc.nRST_STOP"),
        _field("nRST_STDBY", 14, 1, "bool", "option.field.nRST_STDBY",
               "option.desc.nRST_STDBY"),
        _field("nRST_SHDW", 15, 1, "bool", "option.field.nRST_SHDW",
               "option.desc.nRST_SHDW"),
        _field("IWDG_SW", 16, 1, "bool", "option.field.IWDG_SW",
               "option.desc.IWDG_SW"),
        _field("IWDG_STOP", 17, 1, "bool", "option.field.IWDG_STOP",
               "option.desc.IWDG_STOP"),
        _field("IWDG_STDBY", 18, 1, "bool", "option.field.IWDG_STDBY",
               "option.desc.IWDG_STDBY"),
        _field("WWDG_SW", 19, 1, "bool", "option.field.WWDG_SW",
               "option.desc.WWDG_SW"),
        _field("RAM_PARITY_CHECK", 22, 1, "bool",
               "option.field.RAM_PARITY_CHECK", "option.desc.RAM_PARITY_CHECK"),
        _field("nBOOT_SEL", 24, 1, "bool", "option.field.nBOOT_SEL",
               "option.desc.nBOOT_SEL"),
        _field("nBOOT1", 25, 1, "bool", "option.field.nBOOT1",
               "option.desc.nBOOT1"),
        _field("nBOOT0", 26, 1, "bool", "option.field.nBOOT0",
               "option.desc.nBOOT0"),
        _field("NRST_MODE", 27, 2, "uint", "option.field.NRST_MODE",
               "option.desc.NRST_MODE"),
        _field("IRHEN", 29, 1, "bool", "option.field.IRHEN",
               "option.desc.IRHEN"),
    ]
    return [
        {
            "key": "OPTR", "name": "FLASH_OPTR",
            "read_offset": 0x20, "write_offset": 0x20,
            "label_key": "option.reg.OPTR", "note_key": "option.note.OPTR",
            "fields": optr_fields, "write_mask": _fields_mask(optr_fields),
        },
        *[
            {
                "key": key, "name": name,
                "read_offset": offset, "write_offset": offset,
                "label_key": f"option.reg.{key}",
                "note_key": f"option.note.{key}",
                "fields": [], "write_mask": 0xFFFFFFFF,
            }
            for key, name, offset in (
                ("PCROP1ASR", "FLASH_PCROP1ASR", 0x24),
                ("PCROP1AER", "FLASH_PCROP1AER", 0x28),
                ("WRP1AR", "FLASH_WRP1AR", 0x2C),
                ("WRP1BR", "FLASH_WRP1BR", 0x30),
                ("PCROP1BSR", "FLASH_PCROP1BSR", 0x34),
                ("PCROP1BER", "FLASH_PCROP1BER", 0x38),
                ("SECR", "FLASH_SECR", 0x80),
            )
        ],
    ]


def _h7_registers() -> list[dict[str, Any]]:
    optsr_fields = [
        _field("BOR_LEV", 2, 2, "enum", "option.field.BOR_LEV",
               "option.desc.BOR_LEV", options=[
                   _enum_option(0, "option.bor_h7.level0"),
                   _enum_option(1, "option.bor_h7.level1"),
                   _enum_option(2, "option.bor_h7.level2"),
                   _enum_option(3, "option.bor_h7.level3"),
               ]),
        _field("IWDG1_SW", 4, 1, "bool", "option.field.IWDG1_SW",
               "option.desc.IWDG1_SW"),
        _field("NRST_STOP_D1", 6, 1, "bool", "option.field.NRST_STOP_D1",
               "option.desc.NRST_STOP_D1"),
        _field("NRST_STBY_D1", 7, 1, "bool", "option.field.NRST_STBY_D1",
               "option.desc.NRST_STBY_D1"),
        _rdp_field(8, 0x55),
        _field("FZ_IWDG_STOP", 17, 1, "bool", "option.field.FZ_IWDG_STOP",
               "option.desc.FZ_IWDG_STOP"),
        _field("FZ_IWDG_SDBY", 18, 1, "bool", "option.field.FZ_IWDG_SDBY",
               "option.desc.FZ_IWDG_SDBY"),
        _field("ST_RAM_SIZE", 19, 2, "uint", "option.field.ST_RAM_SIZE",
               "option.desc.ST_RAM_SIZE"),
        _field("SECURITY", 21, 1, "bool", "option.field.SECURITY",
               "option.desc.SECURITY"),
        _field("NRST_STOP_D2", 24, 1, "bool", "option.field.NRST_STOP_D2",
               "option.desc.NRST_STOP_D2"),
        _field("NRST_STBY_D2", 25, 1, "bool", "option.field.NRST_STBY_D2",
               "option.desc.NRST_STBY_D2"),
        _field("IO_HSLV", 29, 1, "bool", "option.field.IO_HSLV",
               "option.desc.IO_HSLV"),
    ]
    optsr2_fields = [
        _field("TCM_AXI_SHARED", 0, 2, "uint", "option.field.TCM_AXI_SHARED",
               "option.desc.TCM_AXI_SHARED"),
        _field("CPUFREQ_BOOST", 2, 1, "bool", "option.field.CPUFREQ_BOOST",
               "option.desc.CPUFREQ_BOOST"),
    ]
    # H7 的 CURRENT / PROGRAM 在独立寄存器；读用 CUR 偏移、写用 PRG 偏移。
    return [
        {
            "key": "OPTSR", "name": "FLASH_OPTSR",
            "read_offset": 0x1C, "write_offset": 0x20,
            "label_key": "option.reg.OPTSR", "note_key": "option.note.OPTSR",
            "fields": optsr_fields, "write_mask": _fields_mask(optsr_fields),
        },
        {
            "key": "PRAR", "name": "FLASH_PRAR",
            "read_offset": 0x28, "write_offset": 0x2C,
            "label_key": "option.reg.PRAR", "note_key": "option.note.PRAR",
            "fields": [], "write_mask": 0x8FFF0FFF,
        },
        {
            "key": "SCAR", "name": "FLASH_SCAR",
            "read_offset": 0x30, "write_offset": 0x34,
            "label_key": "option.reg.SCAR", "note_key": "option.note.SCAR",
            "fields": [], "write_mask": 0x8FFF0FFF,
        },
        {
            "key": "WPSN", "name": "FLASH_WPSN",
            "read_offset": 0x38, "write_offset": 0x3C,
            "label_key": "option.reg.WPSN", "note_key": "option.note.WPSN",
            "fields": [], "write_mask": 0xFF,
        },
        {
            "key": "BOOT", "name": "FLASH_BOOT",
            "read_offset": 0x40, "write_offset": 0x44,
            "label_key": "option.reg.BOOT", "note_key": "option.note.BOOT",
            "fields": [], "write_mask": 0xFFFFFFFF,
        },
        {
            "key": "OPTSR2", "name": "FLASH_OPTSR2",
            "read_offset": 0x70, "write_offset": 0x74,
            "label_key": "option.reg.OPTSR2", "note_key": "option.note.OPTSR2",
            "fields": optsr2_fields, "write_mask": _fields_mask(optsr2_fields),
        },
    ]


FAMILIES: dict[str, dict[str, Any]] = {
    "stm32g0": {
        "key": "stm32g0", "label": "STM32G0",
        "driver": "stm32l4x", "flash_base": 0x40022000,
        "apply": "option_load",
        "registers": _g0_registers(),
    },
    "stm32g4": {
        "key": "stm32g4", "label": "STM32G4",
        "driver": "stm32l4x", "flash_base": 0x40022000,
        "apply": "option_load",
        "registers": _g4_registers(),
    },
    "stm32h7": {
        "key": "stm32h7", "label": "STM32H7",
        "driver": "stm32h7x", "flash_base": 0x52002000,
        "apply": "reset_run",
        "registers": _h7_registers(),
    },
}

# 允许的等级值（用于后端复核 RDP Level 2 / 降级擦除确认）
RDP_LEVEL0 = 0xAA
RDP_LEVEL1_VALUES = (0xBB, 0x55)
RDP_LEVEL2 = 0xCC


# ---------------------------------------------------------------- 目标 / 命令

def family_for_target(target: str) -> dict[str, Any] | None:
    """按 OpenOCD target 名称识别芯片家族；只支持 stm32g0/g4/h7。"""
    text = str(target or "").lower()
    for key in ("stm32g0", "stm32g4", "stm32h7"):
        if key in text:
            return FAMILIES[key]
    return None


def register_by_key(family: dict[str, Any], key: str) -> dict[str, Any] | None:
    for register in family["registers"]:
        if register["key"] == key:
            return register
    return None


def rdp_field(family: dict[str, Any]) -> dict[str, Any] | None:
    for register in family["registers"]:
        for field in register.get("fields", []):
            if field.get("risk") == "rdp":
                return field
    return None


def read_argv(openocd: str, cfg: str, family: dict[str, Any]) -> list[str]:
    """单次 OpenOCD 会话读取所有选项寄存器（init → option_read… → shutdown）。"""
    argv = [str(openocd), "-f", str(cfg), "-c", "init"]
    for register in family["registers"]:
        argv.extend(["-c", f"{family['driver']} option_read 0 "
                          f"0x{int(register['read_offset']):x}"])
    argv.extend(["-c", "shutdown"])
    return argv


def write_argv(openocd: str, cfg: str, family: dict[str, Any],
               changes: dict[str, int], *, apply: bool = True) -> list[str]:
    """生成写入命令；changes 为 {寄存器 key: 新值}，按寄存器 write_mask 掩码。"""
    argv = [str(openocd), "-f", str(cfg), "-c", "init"]
    for key, raw_value in changes.items():
        register = register_by_key(family, key)
        if register is None:
            raise ValueError(f"未知选项寄存器：{key}")
        value = int(raw_value) & 0xFFFFFFFF & int(register["write_mask"])
        argv.extend([
            "-c",
            f"{family['driver']} option_write 0 "
            f"0x{int(register['write_offset']):x} 0x{value:x} "
            f"0x{int(register['write_mask']):x}",
        ])
    if apply:
        if family.get("apply") == "option_load":
            # stm32l4x 必须显式 option_load 才会重新装载选项字节并复位芯片。
            argv.extend(["-c", f"{family['driver']} option_load 0"])
        else:
            # H7 的 option_write 只完成编程；复位后新选项才生效（保持运行）。
            argv.extend(["-c", "reset run"])
    argv.extend(["-c", "shutdown"])
    return argv


def parse_read_output(output: str, family: dict[str, Any]) -> dict[str, int]:
    """从 OpenOCD 输出解析选项寄存器值。

    优先按带地址的 "Option Register: <0x...> = 0x..." 映射；如果输出只有裸值
    （xPack OpenOCD 0.12.0-7 的 stm32l4x option_read 行为），则按命令行顺序
    （与 family["registers"] 顺序一致）逐个对应。
    """
    text = str(output or "")
    base = int(family["flash_base"])
    offsets = {int(reg["read_offset"]): reg["key"] for reg in family["registers"]}
    values: dict[str, int] = {}
    for line in text.splitlines():
        match = _OPTION_LINE.search(line)
        if not match:
            continue
        address = int(match.group(1), 16)
        value = int(match.group(2), 16)
        key = offsets.get(address - base)
        if key is not None:
            values[key] = value
    if len(values) < len(family["registers"]):
        plain = [int(line.strip(), 16) for line in text.splitlines()
                 if _PLAIN_HEX_LINE.match(line.strip())]
        if len(plain) >= len(family["registers"]):
            for register, value in zip(family["registers"], plain):
                values.setdefault(register["key"], value)
    missing = [reg["key"] for reg in family["registers"] if reg["key"] not in values]
    if missing:
        raise ValueError(f"OpenOCD 输出缺少选项寄存器：{', '.join(missing)}")
    return values


def parse_device_info(output: str) -> dict[str, Any]:
    """提取 OpenOCD init 打印的芯片信息（device idcode/RDP/flash size/mode）。"""
    text = str(output or "")
    info: dict[str, Any] = {}
    match = _DEVICE_ID.search(text)
    if match:
        info["idcode"] = int(match.group(1), 16)
        info["chip"] = match.group(2).strip()
    match = _RDP_INFO.search(text)
    if match:
        info["rdp_level"] = int(match.group(1))
        info["rdp_value"] = int(match.group(2), 16)
    match = _FLASH_SIZE.search(text)
    if match:
        info["flash_size_kib"] = int(match.group(1))
    match = _FLASH_MODE.search(text)
    if match:
        info["flash_mode"] = match.group(1).strip().lower()
    return info


def error_hint(output: str) -> str:
    """提取 OpenOCD 输出里最后一条错误行，作为给用户看的简短原因。"""
    hint = ""
    for line in str(output or "").splitlines():
        text = line.strip()
        if text and _ERROR_LINE.search(text):
            hint = text
    return hint


def decode_registers(family: dict[str, Any],
                     values: dict[str, int],
                     info: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """生成 API 返回的寄存器列表（附当前字段数值，便于前端直接渲染）。

    info 来自 parse_device_info：G4 单 Bank 型号把不存在的 Bank2 寄存器
    标为 applicable=false，前端仍保留其读数值供 expected 校验，但不显示。
    """
    info = info or {}
    single_bank = (family["key"] == "stm32g4"
                   and str(info.get("flash_mode", "")).lower() == "single-bank")
    result: list[dict[str, Any]] = []
    for register in family["registers"]:
        raw = int(values.get(register["key"], 0)) & 0xFFFFFFFF
        fields: list[dict[str, Any]] = []
        for field in register.get("fields", []):
            item = dict(field)
            item["value"] = (raw & int(field["mask"])) >> int(field["shift"])
            fields.append(item)
        applicable = not (single_bank and register["key"] in _SINGLE_BANK_HIDE)
        result.append({
            "key": register["key"],
            "name": register["name"],
            "read_offset": register["read_offset"],
            "write_offset": register["write_offset"],
            "offset_text": (
                f"0x{register['read_offset']:02X}" if register["read_offset"] == register["write_offset"]
                else f"0x{register['read_offset']:02X} / 0x{register['write_offset']:02X}"
            ),
            "label_key": register["label_key"],
            "note_key": register["note_key"],
            "write_mask": register["write_mask"],
            "fields": fields,
            "value": raw,
            "applicable": applicable,
        })
    return result


def field_value(field: dict[str, Any], register_value: int) -> int:
    """读取一个字段的当前值（供调用方/测试校验）。"""
    return (int(register_value) & int(field["mask"])) >> int(field["shift"])


def set_field_value(field: dict[str, Any], register_value: int, value: int) -> int:
    """把字段值写回寄存器（保留其它位；供调用方/测试使用）。"""
    mask = int(field["mask"])
    shift = int(field["shift"])
    raw = int(register_value) & 0xFFFFFFFF
    return (raw & ~mask) | ((int(value) << shift) & mask)
