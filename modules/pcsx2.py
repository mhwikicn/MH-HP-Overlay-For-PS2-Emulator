import ctypes
import pymem
import pefile
from modules.utils import read_int

EE_MEMORY_SIZE = 0x2000000  # 32MB


class MEMORY_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_void_p),
        ("AllocationBase", ctypes.c_void_p),
        ("AllocationProtect", ctypes.c_ulong),
        ("PartitionId", ctypes.c_ushort),
        ("RegionSize", ctypes.c_size_t),
        ("State", ctypes.c_ulong),
        ("Protect", ctypes.c_ulong),
        ("Type", ctypes.c_ulong),
    ]


def _get_eemem_export_address(process_handle, process_name):
    module = pymem.process.module_from_name(process_handle, process_name)
    base = module.lpBaseOfDll

    # Parse PE only for the Export Table
    pe = pefile.PE(module.filename, fast_load=True)
    pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_EXPORT']])

    exports = getattr(pe, "DIRECTORY_ENTRY_EXPORT", None)
    if exports is None:
        return None

    eemem_rva = next(
        (exp.address for exp in exports.symbols
         if exp.name and exp.name.decode(errors="ignore") == "EEmem"),
        None
    )

    if eemem_rva is None:
        return None

    return base + eemem_rva


def _scan_ee_memory_candidates(pid):
    PROCESS_QUERY_INFORMATION = 0x0400
    PROCESS_VM_READ = 0x0010
    MEM_COMMIT = 0x1000
    READABLE_PROTECTIONS = {0x02, 0x04, 0x08, 0x20, 0x40, 0x80}

    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = kernel32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not handle:
        return []

    results = []
    try:
        address = 0x10000
        max_address = 0x7FFFFFFF0000
        mbi = MEMORY_BASIC_INFORMATION()
        for _ in range(100000):
            if address >= max_address:
                break
            if not kernel32.VirtualQueryEx(
                handle, ctypes.c_void_p(address), ctypes.byref(mbi), ctypes.sizeof(mbi)
            ):
                break
            base = mbi.BaseAddress or 0
            size = mbi.RegionSize
            if (
                mbi.State == MEM_COMMIT
                and (mbi.Protect & 0xFF) in READABLE_PROTECTIONS
                and size >= EE_MEMORY_SIZE
            ):
                results.append(base)
            next_address = base + size
            if next_address <= address:
                break
            address = next_address
    finally:
        kernel32.CloseHandle(handle)
    return results


def get_memory_base_candidates(pid, process_name):
    process_handle = pymem.process.open(pid)
    candidates = []

    export_address = None
    try:
        export_address = _get_eemem_export_address(process_handle, process_name)
    except Exception:
        export_address = None

    if export_address:
        try:
            pointer = read_int(process_handle, export_address, 8)
            if pointer:
                candidates.append(pointer)
        except Exception:
            pass
        if export_address not in candidates:
            candidates.append(export_address)

    try:
        for address in _scan_ee_memory_candidates(pid):
            if address not in candidates:
                candidates.append(address)
    except Exception:
        pass

    return candidates


def get_memory_base_address(pid, process_name):
    process_handle = pymem.process.open(pid)
    export_address = _get_eemem_export_address(process_handle, process_name)
    if export_address is None:
        raise Exception("EEmem no encontrado en exports")

    base_address = read_int(process_handle, export_address, 8)
    if base_address:
        return base_address
    return export_address
