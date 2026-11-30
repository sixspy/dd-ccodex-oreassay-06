window.OADashboard = {
  props: ["refreshKey"],
  data() { return { d: null, err: "" }; },
  watch: { refreshKey() { this.load(); } },
  async mounted() { await this.load(); },
  methods: {
    async load() {
      try { this.d = await OAApi.dashboard(); this.err = ""; }
      catch (e) { this.err = e.message; }
    }
  },
  template: `
  <div class="view-dashboard">
    <h2 class="section-title">化验交割总览</h2>
    <div class="msg err" v-if="err">{{ err }}</div>
    <div class="grid-cards" v-if="d">
      <div class="stat" v-for="(v,k) in statMap" :key="k"><div class="k">{{ k }}</div><div class="v">{{ v }}</div></div>
    </div>
    <div class="panel" v-if="d">
      <h3>业务骨架</h3>
      <p>{{ d.skeleton }}</p>
      <h3>H3 备择写路径</h3>
      <ul><li v-for="(h,i) in d.h3_candidates" :key="i">{{ h }}</li></ul>
      <h3>矿批状态分布</h3>
      <div class="grid-cards">
        <div class="stat" v-for="(v,k) in d.lots_by_status" :key="k">
          <div class="k">{{ k }}</div><div class="v">{{ v }}</div>
        </div>
      </div>
    </div>
    <div class="panel" v-if="d">
      <h3>闭批封样闸 · 样流止</h3>
      <div class="grid-cards">
        <div class="stat"><div class="k">闭批矿批</div><div class="v">{{ d.closed_lots }}</div></div>
        <div class="stat"><div class="k">可封待样</div><div class="v">{{ d.seal_ready_draft }}</div></div>
        <div class="stat"><div class="k">闭批挡样</div><div class="v">{{ d.seal_blocked_draft }}</div></div>
        <div class="stat"><div class="k">互斥键</div><div class="v" style="font-size:0.98rem">{{ d.seal_ledger.mutex_key }}</div></div>
      </div>
      <p class="muted">
        可封待样 {{ d.seal_ready_draft }} + 闭批挡样 {{ d.seal_blocked_draft }} = 待封草稿 {{ d.samples_draft }}；
        闭批矿批草稿样不计入可封齐套。
      </p>
      <template v-if="hasBan">
        <table class="data-table">
          <thead><tr><th>lot_code</th><th>closed_at</th><th>closed_by</th><th>草稿样</th><th>影子草案</th><th>封样栏</th></tr></thead>
          <tbody>
            <tr v-for="b in d.seal_ban" :key="b.lot_id" class="row-bad">
              <td>{{ b.lot_code }}</td><td>{{ b.closed_at }}</td><td>{{ b.closed_by }}</td>
              <td>{{ b.draft_samples }}</td><td>{{ b.shadow_drafts }}</td>
              <td><span class="badge stub">封死</span></td>
            </tr>
          </tbody>
        </table>
      </template>
      <p class="foot" v-else>暂无闭批矿批。</p>
      <h3>账实联检（矿批态 × 封样册）</h3>
      <p class="muted">
        跨表账实：关闭后新封 {{ d.seal_ledger.late_seals }} 条；
        <span :class="d.seal_ledger.consistent ? 'msg ok' : 'msg err'">
          {{ d.seal_ledger.consistent ? "账实相符" : "存在关批后新封，须复核" }}
        </span>
      </p>
      <template v-if="hasLate">
        <table class="data-table">
          <thead><tr><th>sample_code</th><th>lot_code</th><th>closed_at</th><th>sealed_at</th></tr></thead>
          <tbody>
            <tr v-for="i in d.seal_ledger.late_seal_items" :key="i.sample_code" class="row-bad">
              <td>{{ i.sample_code }}</td><td>{{ i.lot_code }}</td><td>{{ i.closed_at }}</td><td>{{ i.sealed_at }}</td>
            </tr>
          </tbody>
        </table>
      </template>
    </div>
  </div>`,
  computed: {
    hasBan() { return !!(this.d && this.d.seal_ban && this.d.seal_ban.length); },
    hasLate() { return !!(this.d && this.d.seal_ledger && this.d.seal_ledger.late_seal_items && this.d.seal_ledger.late_seal_items.length); },
    statMap() {
      if (!this.d) return {};
      const d = this.d;
      return {
        "矿山": d.mines,
        "矿批": d.ore_lots,
        "已封样": d.samples_sealed,
        "待封样": d.samples_draft,
        "正式证": d.official_grade_certs,
        "扣湿锁定": d.moisture_locked,
        "交割回写": d.settle_posted,
        "发运放行": d.ship_released,
        "在检批次": d.assay_running,
        "开放退样": d.open_rejects,
        "化验台": d.lab_benches,
      };
    },
  },
};
