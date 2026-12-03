"""General actions: bridge ping, batch writes.

Split out of actions_registry.py (2026-12-02); see actions_registry.py for how the parts are loaded."""
from __future__ import annotations

from .actions_core import REGISTRY, _diff_facts, _facts, action


# ---------------- 示例 / 已有能力的别名 ----------------

@action('ping_bridge', '检查注入 DLL 的管道是否在线（返回 DLL 版本和主线程 ID）')
def _ping(ctx) -> dict:
    return ctx.pipe().ping()


# ---------------- Batch writes (2026-12-02: recruiting 14 armies took 3 min, every write dumps the save before and after) ----------------
@action('batch', '一次执行多个 run_action 操作，写前写后只核对一次（每个写操作单独调会各导出两次存档、10–15 秒；批量只导出两次）。'
        '例：{calls: [{name: "recruit_army", params: {planet_id: 3, army_type: "assault_army"}}, …]}。每个调用单独报 ok / 错误，不因一个失败而停',
        params={'calls': '[{name, params}] 列表（name 来自 list_actions）', 'verify': '写前写后对比一次（默认 true；false = 只下令，不导出）',
                'stop_on_error': '遇到第一个失败就停，默认 false'})
def _batch(ctx, calls, verify: bool = True, stop_on_error: bool = False) -> dict:
    import time
    if not isinstance(calls, list) or not calls:
        raise ValueError('calls 要是非空列表：[{name, params}]')
    if len(calls) > 100:
        raise ValueError('一次最多 100 个调用')
    for c in calls:
        if not isinstance(c, dict) or c.get('name') not in REGISTRY:
            raise ValueError(f'不认识的调用：{c}（name 要来自 list_actions）')
        if c['name'] in ('batch', 'load_game', 'new_game', 'exit_to_menu'):
            raise ValueError(f'{c["name"]} 不能放进 batch')
    before = None
    if verify:
        try:
            before = _facts(ctx.snapshot(0))
        except Exception:  # noqa: BLE001
            before = None
    results = []
    t0 = time.time()
    for c in calls:
        try:
            r = REGISTRY[c['name']].raw(ctx, **(c.get('params') or {}))
            ok = bool(r.get('ok', True)) if isinstance(r, dict) else True
            row = {'name': c['name'], 'params': c.get('params'), 'ok': ok}
            if isinstance(r, dict):  # keep everything the action returned (warning, move, merged_into ...), not just output
                row.update({k: v for k, v in r.items() if k not in ('ok', 'name', 'params')})
            else:
                row['output'] = r
            results.append(row)
        except Exception as e:  # noqa: BLE001
            ok = False
            results.append({'name': c['name'], 'params': c.get('params'), 'ok': False, 'error': f'{type(e).__name__}: {e}'})
        if stop_on_error and not ok:
            break
    out = {'ok': all(r['ok'] for r in results), 'done': len(results), 'of': len(calls), 'results': results,
           'orders_s': round(time.time() - t0, 1)}
    if verify and before is not None:
        changes = []
        for i in range(3):
            if i:
                time.sleep(0.5)
            try:
                changes = _diff_facts(before, _facts(ctx.snapshot(0)))
            except Exception as e:  # noqa: BLE001
                changes = [f'(对比失败：{type(e).__name__}: {e})']
                break
            if changes:
                break
        out['changes'] = changes
        out['confirmed'] = bool(changes)
        if any(r['ok'] for r in results) and not changes:
            out['warning'] = '有调用报成功，但存档里看不到任何变化——用相关只读工具核对'
    return out
