"""Command entry: graphical server or headless evidence report.

Usage:
    python -m acs.main                 # launch the graphical web entry
    python -m acs.main --headless      # write reports/headless_report.html
    python -m acs.main --port 9000
"""
from __future__ import annotations

import argparse

from .demos import run_headless
from .server import serve


def main(argv=None):
    parser = argparse.ArgumentParser(description="动作约束栈（纸关节）")
    parser.add_argument("--headless", action="store_true",
                        help="不启动图形入口，直接生成无头验证报告")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--report", default=None)
    args = parser.parse_args(argv)

    if args.headless:
        path = run_headless(args.report)
        print(f"无头验证报告已写入: {path}")
        return
    serve(host=args.host, port=args.port, open_browser=not args.no_browser)


if __name__ == "__main__":
    main()
