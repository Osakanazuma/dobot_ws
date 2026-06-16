import os
from dobot_driver.interface import Interface

# Get port from environment variable or default to /dev/ttyUSB0
port = os.environ.get('DOBOT_PORT', '/dev/ttyUSB0')
print(f"[DEBUG] Using port: {port}")
print(f"[DEBUG] DOBOT_PORT env var: {os.environ.get('DOBOT_PORT', 'NOT SET')}")
bot = Interface(port)