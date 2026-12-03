import re
from collections import Counter
from spotify_archive_common import load_state

counts = Counter()
for v in load_state()["songs"].values():
    if v["status"] != "no_audio":
        continue
    lines = re.findall(r"ERROR: .*", v.get("error_msg", ""))
    reason = re.sub(r"\[youtube\] \S+:", "[youtube]", lines[-1])[:160] if lines else "(no ERROR line saved)"
    counts[reason] += 1

for reason, n in counts.most_common(10):
    print(n, reason)