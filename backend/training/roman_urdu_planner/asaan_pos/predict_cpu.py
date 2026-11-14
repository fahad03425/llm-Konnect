"""Run a locally trained CPU planner artifact on a new question."""
import argparse
import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent))
from cpu_planner import CPUPlanner,grouped_schema
ROOT=Path(__file__).parent
def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--model",type=Path,default=ROOT/"artifacts/cpu_planner.joblib")
    parser.add_argument("--question",required=True)
    args=parser.parse_args()
    # Only load artifacts made by this project's local CPU training script.
    model=CPUPlanner.load(args.model)
    print(json.dumps(model.predict(args.question,grouped_schema()),ensure_ascii=False,indent=2))
if __name__=="__main__":main()
