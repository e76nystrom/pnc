import ctypes
import json
from pathlib import Path
import wx
from AlibreJson import jsonToInternal
from geometry import Arc, Line
from types import SimpleNamespace

GET_FIXTURE = 0
GET_PART    = 1
PING_BRIDGE = 2

def parseAlibreJson(json_str: str):
    """Converts a JSON string from AlibreBridge into dot-accessible Python objects."""
    return json.loads(json_str, object_hook=lambda d: SimpleNamespace(**d))

class AlibreBridgeClient:
    """Thin ctypes wrapper around AlibreBridge.dll."""

    def __init__(self, dll_path: Path):
        self.dll_path = Path(dll_path)
        self._lib = None

    def _ensure_loaded(self):
        if self._lib is None:
            if not self.dll_path.exists():
                raise FileNotFoundError(f"DLL not found: {self.dll_path}")
            lib = ctypes.CDLL(str(self.dll_path))
            lib.RunAlibreCommand.argtypes = [ctypes.c_char_p]
            lib.RunAlibreCommand.restype = ctypes.c_void_p
            lib.FreeAlibreString.argtypes = [ctypes.c_void_p]
            self._lib = lib

    def run_command(self, command_dict: dict) -> tuple[dict, list[Line | Arc]] | None:
        self._ensure_loaded()
        payload = json.dumps(command_dict).encode("utf-8")
        raw_ptr = self._lib.RunAlibreCommand(payload)
        if not raw_ptr:
            # return {"status": "error", "message": "DLL returned a null pointer"}
            return None
        try:
            text = ctypes.cast(raw_ptr, ctypes.c_char_p).value.decode("utf-8")
            jsonDict = json.loads(text)
            l = jsonToInternal(jsonDict)
            # result = json.loads(text)
            return jsonDict, l
        finally:
            self._lib.FreeAlibreString(raw_ptr)

class AlibreBridgePanel(wx.Panel):
    """Reusable wx.Panel for selecting and running Alibre CAD actions."""

    def __init__(self, parent, frame, dll_path: Path, on_data_loaded=None):
        super().__init__(parent)
        self.frame = frame
        self.client = AlibreBridgeClient(dll_path)
        self.on_data_loaded = on_data_loaded  # Optional callback(dict) for your CAM engine
        self.last_data = None

        # Map display labels -> command payloads
        self.actions = [
            ("Get Fixture", {"command": "extract_selection"}),
            ("Get Part",    {"command": "extract_selection"}),
            ("Ping Bridge", {"command": "ping"}),
        ]

        self._build_ui()

    def _build_ui(self):
        main_sizer = wx.BoxSizer(wx.VERTICAL)

        # Top control bar: Action dropdown + Run button
        control_sizer = wx.BoxSizer(wx.HORIZONTAL)

        lbl = wx.StaticText(self, label="Action:")
        self.action_choice = wx.Choice(self, choices=[name for name, _ in self.actions])
        self.action_choice.SetSelection(0)

        self.run_btn = wx.Button(self, label="Run Action")
        self.run_btn.Bind(wx.EVT_BUTTON, self._on_run_action)

        control_sizer.Add(lbl, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        control_sizer.Add(self.action_choice, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        control_sizer.Add(self.run_btn, 0, wx.ALIGN_CENTER_VERTICAL)

        main_sizer.Add(control_sizer, 0, wx.EXPAND | wx.ALL, 8)

        # Output log box for status & JSON inspection
        self.log_box = wx.TextCtrl(
            self,
            style=wx.TE_MULTILINE | wx.TE_READONLY | wx.HSCROLL,
        )
        font = wx.Font(
            9,
            wx.FONTFAMILY_TELETYPE,
            wx.FONTSTYLE_NORMAL,
            wx.FONTWEIGHT_NORMAL,
        )
        self.log_box.SetFont(font)

        main_sizer.Add(self.log_box, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self.SetSizer(main_sizer)

    def _on_run_action(self, _):
        idx = self.action_choice.GetSelection()
        if idx == wx.NOT_FOUND:
            return

        action_name, cmd_payload = self.actions[idx]
        self.log_box.AppendText(f"--- Running: {action_name} ---\n")

        # try:
        if True:
            retVal = self.client.run_command(cmd_payload)
            if retVal is None:
                self.log_box.AppendText("no result\n")
                return

            result, seg = retVal
            self.last_data = result

            # jsonData = parseAlibreJson(result.decode("utf-8"))

            status = result.get("status", "unknown")
            self.log_box.AppendText(f"Status: {status}\n")
            self.log_box.AppendText(json.dumps(result, indent=2) + "\n\n")

            # Forward valid geometry to your CAM program if a callback was provided
            if status == "ok" and callable(self.on_data_loaded):
                self.on_data_loaded(idx, result, seg)

        # except Exception as exc:
        #     print("_on_run_action ", exc)
        #     self.log_box.AppendText(f"Error: {exc}\n\n")
