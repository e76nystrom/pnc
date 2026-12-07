import ctypes
import json
from pathlib import Path

# 1. Point to your compiled x64 DLL (adjust path for Visual Studio or CLion build folder)
DLL_PATH = Path(r"C:\Development\Python\Pnc\Alibre\x64\ReleaseDLL\Alibre.dll")

# 2. Load the DLL and declare C function argument/return types
lib = ctypes.CDLL(str(DLL_PATH))
lib.RunAlibreCommand.argtypes = [ctypes.c_char_p]
lib.RunAlibreCommand.restype = ctypes.c_void_p  # Keep raw address so FreeAlibreString works
lib.FreeAlibreString.argtypes = [ctypes.c_void_p]


def send_alibre_command(command_dict: dict) -> dict:
    """Sends a Python dict as JSON to the C++ DLL and returns the response as a Python dict."""
    # Convert Python dict -> UTF-8 JSON bytes
    payload_bytes = json.dumps(command_dict).encode("utf-8")

    # Call C++ DLL
    raw_ptr = lib.RunAlibreCommand(payload_bytes)
    if not raw_ptr:
        return {"status": "error", "message": "DLL returned a null pointer"}

    try:
        # Read C string from pointer and convert JSON string -> Python dict
        json_str = ctypes.cast(raw_ptr, ctypes.c_char_p).value.decode("utf-8")
        return json.loads(json_str)
    finally:
        # Free the heap buffer allocated by C++ (delete[] buffer)
        lib.FreeAlibreString(raw_ptr)


if __name__ == "__main__":
    # Test 1: Simple ping check
    ping_result = send_alibre_command({"command": "ping"})
    print("Ping dict:", ping_result)

    # Test 2: Extract current selection from Alibre
    data = send_alibre_command({"command": "extract_selection"})
    print("Status:", data.get("status"))

    # Pretty-print the parsed dictionary back out to verify structure
    print(json.dumps(data, indent=2))
