export const auditView = `
<section class="view audit" v-if="tab===9">
  <header class="view-head"><h2>操作审计</h2><p class="muted">关闸、出清、封存与结算留痕；失败与互斥败方均须落痕</p></header>
  <div class="toolbar">
    <select v-model="auditFilter">
      <option value="">全部动作</option>
      <option value="跑出清">跑出清</option>
      <option value="出清失败：拓扑空桩过期">出清失败：拓扑空桩过期</option>
      <option value="出清失败：拓扑版本不一致">出清失败：拓扑版本不一致</option>
      <option value="出清演算互斥失败">出清演算互斥失败</option>
      <option value="刷新拓扑空桩">刷新拓扑空桩</option>
    </select>
  </div>
  <div class="topo-banner" v-if="topology">
    <strong>当前空桩</strong>
    <span><code>{{ topology.topology_version || '缺失' }}</code> · 同步于 {{ topology.synced_at || '—' }}</span>
    <span class="pill" :class="topology.is_stale ? 'locked' : 'formal'">{{ topology.is_stale ? '过期' : '新鲜' }}</span>
  </div>
  <ul class="audit-feed">
    <li v-for="a in filteredAudit" :key="a.id" :class="{ 'audit-fail': isAuditFailure(a.action) }">
      <time>{{ a.created_at }}</time>
      <strong>{{ a.actor }}</strong>
      <span>{{ a.action }}</span>
      <code>{{ a.target }}</code>
    </li>
  </ul>
</section>`;
