import io, sys
ROOT = "C:/Users/NIKA/development/cq-wt-bot/"

def edit(path, pairs):
    raw = open(ROOT + path, encoding="utf-8", newline="").read()
    crlf = "\r\n" in raw
    s = raw.replace("\r\n", "\n")
    for old, new in pairs:
        n = s.count(old)
        if n != 1:
            sys.exit(f"{path}: {n} matches for: {old[:80]!r}")
        s = s.replace(old, new)
    if crlf:
        s = s.replace("\n", "\r\n")
    open(ROOT + path, "w", encoding="utf-8", newline="").write(s)
    print("ok", path, "crlf" if crlf else "lf")

