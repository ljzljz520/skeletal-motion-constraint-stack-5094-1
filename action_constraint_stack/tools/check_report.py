import re
import sys

path = sys.argv[1] if len(sys.argv) > 1 else \
    "/workspace/action_constraint_stack/reports/headless_report.html"
text = open(path, encoding="utf-8").read()
print("size:", len(text))
pattern = re.compile(r"<h2>(\d+)\. (.*?)<span class='(\w+)'>\[(\S+?)\]</span>")
for m in pattern.finditer(text):
    print(m.group(1), m.group(4), m.group(2)[:48])
print("any failure marker:", "失败" in text)
