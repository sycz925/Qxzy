/**
 * 产业地图「只看 N 分以上」过滤：纯函数，便于单测与复用（node 里可直接 import）。
 *
 * 口径（用户 m14848 定稿）：**只过滤标题，不过滤个股**。
 *   - 阶段 / 大类 / 垂直分类：自身平均分 > 阈值才保留
 *   - 保留的标题下，**所有个股都显示**（个股自身分数不参与筛选）
 *
 * 平均分 = 该层所有个股（同层按 stock_code 去重）的 RPS 之和 ÷ 只数 ÷ 3，
 * 由后端 `rps_stats.avg` 直接给出，前端不重算。
 */

export const SCORE_THRESHOLD = 75

function above(avg, minScore) {
  return typeof avg === 'number' && avg > minScore
}

/**
 * 返回过滤后的新 chain（不修改入参）；minScore 为空/0 时原样返回。
 *
 * 规则（父级不过关但子级过关时，父级作为「容器」保留，否则子树会凭空消失）：
 *   1. 阶段自身达标 → 整段（含全部大类/小类/个股）保留
 *   2. 否则保留达标的大类（整块保留）；不达标的大类只保留达标的小类
 *   3. 全都不达标 → 该阶段不显示
 */
export function filterChainByScore(chain, minScore) {
  if (!Array.isArray(chain)) return []
  if (!minScore || minScore <= 0) return chain

  const stages = []
  for (const stage of chain) {
    if (above(stage.rps_stats && stage.rps_stats.avg, minScore)) {
      stages.push(stage)
      continue
    }
    const cats = []
    for (const cat of stage.categories || []) {
      if (above(cat.rps_stats && cat.rps_stats.avg, minScore)) {
        cats.push(cat)
        continue
      }
      const subs = (cat.subcategories || []).filter((sub) => above(sub.rps_stats && sub.rps_stats.avg, minScore))
      if (subs.length) cats.push({ ...cat, subcategories: subs })
    }
    if (cats.length) stages.push({ ...stage, categories: cats })
  }
  return stages
}

/** 过滤后还剩多少只个股（用于「无匹配」提示与开关旁的数量） */
export function countStocks(chain) {
  let n = 0
  for (const stage of chain || []) {
    for (const cat of stage.categories || []) {
      for (const sub of cat.subcategories || []) {
        n += (sub.companies || []).length
      }
    }
  }
  return n
}

/** 当前产业链里最高的环节平均分（用于「没有达标环节」时告诉用户差多少） */
export function maxHeadingScore(chain) {
  let best = null
  for (const stage of chain || []) {
    const scores = [stage.rps_stats && stage.rps_stats.avg]
    for (const cat of stage.categories || []) {
      scores.push(cat.rps_stats && cat.rps_stats.avg)
      for (const sub of cat.subcategories || []) scores.push(sub.rps_stats && sub.rps_stats.avg)
    }
    for (const s of scores) {
      if (typeof s === 'number' && (best === null || s > best)) best = s
    }
  }
  return best
}
