"""照搬上游 tag 1.0.0 app/server/repositories/restricted_release_repository.py
（仅 Mongo→SQLite 存储适配；release_date 保持上游 YYYY-MM-DD 横杠格式）。"""
"""限售股解禁数据 Repository"""

from typing import List, Dict, Any
from datetime import datetime
import db as db_module  # SQLite 数据访问层


class RestrictedReleaseRepository:
    """限售股解禁数据仓储层"""

    def __init__(self):
        # 桌面适配：全部方法经 db_module SQL 实现；保留 collection 属性名占位
        self.collection = 'stock_restricted_release'

    def get_monthly_summary(self, year: int) -> List[Dict[str, Any]]:
        """获取指定年份的月度汇总

        桌面适配：Mongo aggregate($substr(release_date,5,2) 分组) → 等价 SQL
        substr(release_date, 6, 2) 取月份（release_date 为 YYYY-MM-DD 横杠格式）。
        """
        rows = db_module.query(
            "SELECT substr(release_date, 6, 2) AS m, "
            "SUM(release_market_value) AS total_value, COUNT(*) AS stock_count "
            "FROM stock_restricted_release "
            "WHERE release_date >= ? AND release_date <= ? "
            "GROUP BY substr(release_date, 6, 2) ORDER BY m",
            [f"{year}-01-01", f"{year}-12-31"],
        )
        return [
            {
                "month": int(r["m"]),
                "total_value": round(r["total_value"] or 0, 2),
                "stock_count": r["stock_count"],
            }
            for r in rows
        ]

    def get_monthly_detail(self, year: int, month: int) -> List[Dict[str, Any]]:
        """获取指定月份的解禁详情（照上游日期区间与排序）"""
        month_str = f"{month:02d}"
        start_date = f"{year}-{month_str}-01"
        end_date = f"{year}-{month_str}-31"
        return db_module.query(
            "SELECT * FROM stock_restricted_release "
            "WHERE release_date >= ? AND release_date <= ? "
            "ORDER BY release_date ASC",
            [start_date, end_date],
        )

    def upsert_many(self, records: List[Dict[str, Any]]) -> int:
        """批量插入或更新解禁数据

        桌面适配：表无唯一约束，按上游语义手工实现去重键
        (stock_code, release_date, release_type)：先查后 INSERT/UPDATE。
        """
        count = 0
        for record in records:
            try:
                existing = db_module.query(
                    "SELECT rowid FROM stock_restricted_release "
                    "WHERE stock_code = ? AND release_date = ? AND release_type = ?",
                    [record["stock_code"], record["release_date"], record["release_type"]],
                )
                cols = list(record.keys())
                if existing:
                    set_sql = ', '.join(f'{c} = ?' for c in cols)
                    db_module.execute(
                        f'UPDATE stock_restricted_release SET {set_sql} WHERE rowid = ?',
                        [record[c] for c in cols] + [existing[0]['rowid']],
                    )
                else:
                    names = ','.join(cols)
                    marks = ','.join('?' for _ in cols)
                    db_module.execute(
                        f'INSERT INTO stock_restricted_release ({names}) VALUES ({marks})',
                        [record[c] for c in cols],
                    )
                count += 1
            except Exception as e:
                print(f"插入失败 {record.get('stock_code')}: {e}")
        return count

    def delete_by_year(self, year: int) -> int:
        """删除指定年份的数据（重新同步时使用）"""
        res = db_module.execute(
            "DELETE FROM stock_restricted_release WHERE substr(release_date, 1, 5) = ?",
            [f"{year}-"],
        )
        return res.get("changes", 0)

    def get_monthly_market_distribution(self, year: int) -> List[Dict[str, Any]]:
        """获取指定年份各月的市场板块分布"""
        # 获取所有数据（桌面适配：$regex ^YYYY- → substr 前缀比较）
        results = db_module.query(
            "SELECT stock_code, release_date, release_market_value "
            "FROM stock_restricted_release WHERE substr(release_date, 1, 5) = ?",
            [f"{year}-"],
        )
        
        # 按月统计板块分布
        monthly_data = {}
        for r in results:
            month = int(r["release_date"][5:7])
            code = str(r["stock_code"]).strip()
            value = r.get("release_market_value", 0)
            
            # 判断板块
            if code.startswith(('600', '601', '603', '605')):
                market = '上证'
            elif code.startswith(('000', '001', '002', '003')):
                market = '深综'
            elif code.startswith('300'):
                market = '创业板'
            elif code.startswith('688'):
                market = '科创板'
            else:
                market = '其他'
            
            if month not in monthly_data:
                monthly_data[month] = {"month": month, "markets": {}}
            
            if market not in monthly_data[month]["markets"]:
                monthly_data[month]["markets"][market] = 0
            
            monthly_data[month]["markets"][market] += value
        
        return list(monthly_data.values())


# 单例
_repo_instance = None

def get_restricted_release_repository() -> RestrictedReleaseRepository:
    global _repo_instance
    if _repo_instance is None:
        _repo_instance = RestrictedReleaseRepository()
    return _repo_instance
