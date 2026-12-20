import runpy
from pathlib import Path
TestRecordedDecisions = runpy.run_path(str(Path(__file__).parent / 'fixtures/live-qwen-cpu/replay_test.py'))['TestRecordedDecisions']
