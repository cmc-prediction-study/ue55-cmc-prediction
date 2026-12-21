"""Third Person 템플릿 콘텐츠(Content/ 아래 212개)를 사용자의 UE 5.5.4 설치에서 복사하고 sha256으로 확인한다.
템플릿 애셋은 Epic 콘텐츠라 저장소에 넣지 않았다(NOTICE). 목록은 tools/template_content.csv(content_path, engine_path, bytes, sha256).

  python tools/fetch_template_content.py [--engine D:\\UE_5.5]   # 복사와 확인. 하나라도 다르면 종료 1
  python tools/fetch_template_content.py --make                 # (원래 저장소) 추적 중인 Content/에서 목록을 만든다

--engine은 Engine 폴더의 부모(런처 설치의 UE_5.5 폴더)다. 확인한 엔진은 5.5.4, Changelist 40574608이다.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LIST = REPO / "tools" / "template_content.csv"
MAP_DIR = "Content/CmcLab/"  # 이 연구에서 만든 측정 맵. 저장소에 있다
SOURCES = {"ThirdPerson": "Templates/TP_ThirdPerson/Content/ThirdPerson",
           "__ExternalActors__": "Templates/TP_ThirdPerson/Content/__ExternalActors__",
           "__ExternalObjects__": "Templates/TP_ThirdPerson/Content/__ExternalObjects__",
           "Characters": "Templates/TemplateResources/High/Characters/Content",
           "LevelPrototyping": "Templates/TemplateResources/High/LevelPrototyping/Content"}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def engine_path(content_path: str) -> str:
    _, top, rest = content_path.split("/", 2)
    return f"{SOURCES[top]}/{rest}"


def describe(engine: Path) -> str:
    version = engine / "Engine" / "Build" / "Build.version"
    if not version.exists():
        return f"{engine}: Build.version 없음"
    v = json.loads(version.read_text(encoding="utf-8"))
    return f"{engine}: {v.get('MajorVersion')}.{v.get('MinorVersion')}.{v.get('PatchVersion')}, Changelist {v.get('Changelist')}"


def make(engine: Path) -> int:
    listed = subprocess.run(["git", "-C", str(REPO), "ls-files", "-z", "--", "Content"], capture_output=True, check=True).stdout.decode("utf-8")
    rows = []
    for rel in sorted(p for p in listed.split("\0") if p and not p.startswith(MAP_DIR)):
        item, src = REPO / rel, engine / engine_path(rel)
        digest = sha256(item)
        if not src.is_file() or sha256(src) != digest:
            raise SystemExit(f"엔진 템플릿과 다르다: {rel}")
        rows.append({"content_path": rel, "engine_path": engine_path(rel), "bytes": item.stat().st_size, "sha256": digest})
    with LIST.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(f"{describe(engine)}\n{len(rows)}개, {sum(r['bytes'] for r in rows) / 2 ** 20:.2f} MB, 모두 엔진 템플릿과 같다 → {LIST}")
    return 0


def fetch(engine: Path) -> int:
    print(describe(engine))
    copied = same = 0
    bad = []
    with LIST.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    for row in rows:
        target, src = REPO / row["content_path"], engine / row["engine_path"]
        if target.is_file() and sha256(target) == row["sha256"]:
            same += 1
            continue
        if not src.is_file():
            bad.append(f"엔진에 없다: {row['engine_path']}")
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
        copied += 1
        if sha256(target) != row["sha256"]:
            bad.append(f"sha256이 다르다: {row['content_path']}")
    print(f"목록 {len(rows)}개: 복사 {copied}, 이미 같음 {same}, 문제 {len(bad)}")
    for line in bad:
        print("  " + line)
    if bad:
        print("엔진이 5.5.4(Changelist 40574608)인지 본다. 다른 버전의 템플릿은 확인하지 않았다.")
        return 1
    print(f"{len(rows)}개 모두 sha256이 목록과 같다.")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--engine", default=r"D:\UE_5.5", help="UE 5.5.4 설치 폴더(Engine의 부모)")
    parser.add_argument("--make", action="store_true", help="원래 저장소에서 목록을 만든다")
    args = parser.parse_args()
    sys.exit(make(Path(args.engine)) if args.make else fetch(Path(args.engine)))
