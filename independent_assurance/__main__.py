import argparse
import json
from pathlib import Path
from .audit import audit
from .utilisation import measure

def main():
    p=argparse.ArgumentParser()
    sub=p.add_subparsers(dest="command",required=True)
    a=sub.add_parser("audit"); a.add_argument("--manifest",required=True); a.add_argument("--pdf",nargs="+",required=True); a.add_argument("--expectations")
    u=sub.add_parser("utilisation"); u.add_argument("--input",required=True)
    args=p.parse_args()
    def read(path): return json.loads(Path(path).read_text(encoding="utf-8"))
    if args.command=="audit":
        result=audit([Path(x).read_bytes() for x in args.pdf],read(args.manifest),read(args.expectations) if args.expectations else [])
    else:
        result=measure(**read(args.input))
    print(json.dumps(result,indent=2,ensure_ascii=False))

if __name__=="__main__": main()
