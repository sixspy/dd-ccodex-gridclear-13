export const clearingBoardView = `
<section class="view clearing-board" v-if="tab===0">
  <header class="view-head"><h2>出清看板</h2><p class="muted">边际电价、叠供阶梯与空桩演算痕迹</p></header>
  <div class="toolbar">
    <select v-model.number="selectedPeriod" @change="loadPeriodBoard">
      <option v-for="p in periods" :key="p.id" :value="p.id">{{ p.trade_date }} {{ p.period_code }}</option>
    </select>
    <button class="btn accent" v-if="canDispatch" @click="doCloseGate">关申报闸</button>
    <button class="btn" v-if="canDispatch" :disabled="!(topology && topology.formal_clearing_allowed)" :title="topology && topology.formal_clearing_allowed ? '' : topologyStaleReason" @click="doFormalRun">正式出清<span v-if="topology && !topology.formal_clearing_allowed">（拓扑过期）</span></button>
    <button class="btn ghost" v-if="canDispatch" @click="doTrialRun">试算出清</button>
    <button class="btn" v-if="canDispatch" @click="doSealLatest">封存最近快照</button>
  </div>
  <div class="topo-banner" v-if="topology && topology.is_stale">
    <strong>拓扑空桩过期</strong>
    <span>版本 {{ topology.topology_version || '缺失' }} · 同步于 {{ topology.synced_at || '—' }} · {{ topology.stale_reason }}</span>
    <span>过期空桩禁算正式出清；请先刷新空桩读数。</span>
    <button class="btn sm warn" v-if="canDispatch" @click="doRefreshTopo">刷新拓扑空桩</button>
  </div>
  <div class="topo-banner ok" v-else-if="topology">
    <strong>拓扑空桩新鲜</strong>
    <span>版本 {{ topology.topology_version }} · 同步于 {{ topology.synced_at }} · 最新读数</span>
  </div>
  <div class="kpi-grid" v-if="board">
    <motion-card v-for="k in boardKpis" :key="k.label" :label="k.label" :value="k.value"/>
  </div>
  <svg class="merit-svg" viewBox="0 0 480 200" v-if="meritPolyline">
    <polyline :points="meritPolyline" fill="none" stroke="#48f2b5" stroke-width="2"/>
  </svg>
  <table class="data-table"><thead><tr><th>时间</th><th>模式</th><th>边际价</th><th>出清量</th><th>拓扑版本</th><th>输入</th></tr></thead>
    <tbody><tr v-for="r in clearingRuns" :key="r.id"><td>{{r.created_at}}</td><td>{{r.run_mode}}</td><td class="num">{{r.marginal_price}}</td><td class="num">{{r.total_cleared_mwh}}</td><td><code>{{r.topology_version || '—'}}</code></td><td><span class="pill" :class="r.topology_input_stale ? 'draft' : 'formal'">{{ r.topology_input_stale ? '过期输入' : '新鲜' }}</span></td></tr></tbody>
  </table>
</section>`;
