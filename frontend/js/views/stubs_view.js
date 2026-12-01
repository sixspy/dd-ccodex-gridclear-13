export const stubsView = `
<section class="view stubs" v-if="tab===8">
  <header class="view-head"><h2>外部桥接空桩</h2><p class="muted">SCADA 表计与 CIM 拓扑尚未接入；拓扑空桩版本与新鲜度对外可读</p></header>
  <div class="stub-panels">
    <article class="stub-card">
      <h3>SCADA 表计桥</h3>
      <p>拉取现场表计数据将用于偏差校核，当前返回 501。</p>
      <button class="btn" v-if="canDispatch" @click="tryScada">试拉表计</button>
      <p class="err" v-if="stubErr">{{ stubErr }}</p>
    </article>
    <article class="stub-card">
      <h3>CIM 拓扑桥 · 空桩版本</h3>
      <p>电网节点与断面阻塞模型同步留空；出清演算以本读数为演算输入戳。</p>
      <dl class="stub-meta" v-if="topology">
        <dt>拓扑版本</dt><dd><code>{{ topology.topology_version || '缺失' }}</code></dd>
        <dt>同步时刻</dt><dd>{{ topology.synced_at || '—' }}</dd>
        <dt>新鲜度</dt>
        <dd>
          <span class="pill" :class="topology.is_stale ? 'locked' : 'formal'">{{ topology.is_stale ? '过期' : '新鲜' }}</span>
          <span class="muted" v-if="topology.is_stale"> {{ topology.stale_reason }}</span>
        </dd>
        <dt>正式出清</dt><dd>{{ topology.formal_clearing_allowed ? '允许' : '禁止（过期空桩）' }}</dd>
      </dl>
      <div class="inline-form">
        <input v-model="topoForm.topology_version" placeholder="新拓扑版本戳"/>
        <button class="btn" v-if="canDispatch" @click="doRefreshTopo">刷新拓扑空桩</button>
      </div>
      <button class="btn ghost" v-if="canDispatch" @click="tryCim">查询拓扑（501）</button>
      <p class="err" v-if="stubErr">{{ stubErr }}</p>
    </article>
  </div>
</section>`;
