"""读取独立的本地来源资料，并导出第二阶段的登记判定 API。"""
import argparse
import json
from pathlib import Path


def load_sources(directory):
    sources = {}
    for path in sorted(directory.glob("*.json")):
        rows = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError(f"{path.name} 需要对象数组")
        identifiers = [row.get("id") for row in rows]
        if any(not isinstance(key, str) or not key for key in identifiers):
            raise ValueError(f"{path.name} 缺少记录标识")
        if len(identifiers) != len(set(identifiers)):
            raise ValueError(f"{path.name} 的记录标识重复")
        sources[path.stem] = rows
    if not sources:
        raise ValueError("没有本地资料")
    return sources


def describe(sources):
    return [{"source": name, "count": len(rows), "ids": [row["id"] for row in rows]}
            for name, rows in sources.items()]


def read_page(sources, name, offset, limit):
    if offset < 0 or not 1 <= limit <= 50:
        raise ValueError("分页范围无效")
    if name not in sources:
        raise ValueError("来源不存在")
    rows = sources[name]
    end = offset + limit
    return {"source": name, "records": rows[offset:end],
            "next_offset": end if end < len(rows) else None}


# 第二阶段的判定/视图 API 从本入口模块一并导出，沿用第一阶段的导入位置。
# registration 只在函数内部延迟导入 load_sources，因此这里不会形成循环导入。
# 注意：本块必须位于本模块自己的 main() 定义之前/之后但不能在其后用 star 覆盖，
# 以免 registration.main 覆盖下方的资料读取 CLI。
from registration import *  # noqa: E402,F401,F403
from registration import (  # noqa: E402,F401
    effective_items,
    evaluate,
    identity_basis,
    identity_basis_ids,
    qualified_identity_basis,
    resident_view,
    security_view,
    summary,
)


def _parse_time(text):
    try:
        return int(text)
    except (TypeError, ValueError):
        return float(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--records", type=Path, default=Path(__file__).with_name("records"))
    parser.add_argument("--source")
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--report", action="store_true",
                        help="输出身份依据与登记项生效判定（安全经办全量视图）")
    parser.add_argument("--role", choices=("security", "resident", "summary"),
                        default="security", help="--report 时的查看角色")
    parser.add_argument("--person", "--resident", dest="person", default=None,
                        help="--role resident 时必填的居民标识")
    parser.add_argument("--at", type=_parse_time, default=None)
    args = parser.parse_args()
    try:
        sources = load_sources(args.records)
        if args.report:
            if args.role == "resident":
                if not args.person:
                    parser.error("--report --role resident 需要 --person")
                result = resident_view(sources, person=args.person, at=args.at)
            elif args.role == "summary":
                result = summary(sources, at=args.at)
            else:
                result = security_view(sources, person=args.person, at=args.at)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return
        result = (describe(sources) if args.source is None
                  else read_page(sources, args.source, args.offset, args.limit))
    except (ValueError, OSError, KeyError) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
