import os
from pathlib import Path

APP = "rbxgen"
HOME = Path(os.environ.get("RBXGEN_HOME", Path.home() / APP))
HOME.mkdir(parents=True, exist_ok=True)

COOKIE_FILE = HOME / "cookie.bin"
LOG_FILE = HOME / "keepalive.log"
RAW_FILE = HOME / "cookie.raw"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

AUTH = "https://auth.roblox.com"
USERS = "https://users.roblox.com"
GROUPS = "https://groups.roblox.com"
APIS = "https://apis.roblox.com"
ECON = "https://economy.roblox.com"
CDN = "https://apis.rbxcdn.com"
ROBUX_PAGE = "https://www.roblox.com/upgrades/robux"

MAX_PER_TX = 24000