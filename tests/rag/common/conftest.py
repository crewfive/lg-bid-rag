import sys
from pathlib import Path

# 레포 루트를 import 경로에 넣어 `import rag`가 되게 한다.
ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
