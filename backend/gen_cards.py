import argparse
import os
import secrets
import sqlite3

import app as backend_app

# 剔除易混淆字符 0/O/1/I
ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"


def make_code(credits: int) -> str:
    """生成形如 PD8-XXXX-XXXX 的随机卡密"""
    p1 = "".join(secrets.choice(ALPHABET) for _ in range(4))
    p2 = "".join(secrets.choice(ALPHABET) for _ in range(4))
    return f"PD{credits}-{p1}-{p2}"


def generate_batch(count: int, credits: int, out_dir: str = ".") -> str:
    """批量写入卡密到数据库并导出文本文件"""
    backend_app.init_db()
    codes: list[str] = []
    with sqlite3.connect(backend_app.get_db_path(), timeout=10.0) as conn:
        while len(codes) < count:
            candidate = make_code(credits)
            cur = conn.execute(
                "INSERT OR IGNORE INTO redeem_cards (code, credits_left, total_credits) VALUES (?, ?, ?)",
                (candidate, credits, credits),
            )
            if cur.rowcount == 1:
                codes.append(candidate)
        conn.commit()

    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"xianyu_cards_{credits}x_{count}.txt")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(codes) + "\n")
    return out_path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="批量生成闲鱼自动发货卡密")
    parser.add_argument("--count", type=int, default=200, help="生成张数")
    parser.add_argument("--credits", type=int, default=8, help="每张卡包含的AI精修次数")
    parser.add_argument("--out-dir", type=str, default=".", help="导出文本文件目录")
    args = parser.parse_args()
    saved = generate_batch(args.count, args.credits, args.out_dir)
    print(f"[OK] 已写入数据库并导出 {args.count} 张 ({args.credits}次/张) 卡密至: {saved}")
