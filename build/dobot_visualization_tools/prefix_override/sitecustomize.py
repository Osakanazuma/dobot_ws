import sys
if sys.prefix == '/usr':
    sys.real_prefix = sys.prefix
    sys.prefix = sys.exec_prefix = '/home/iwatakazuma/dobot_ws/install/dobot_visualization_tools'
