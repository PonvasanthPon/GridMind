// GRIDMIND × Ecrio Executive Showcase — audited single source of truth.
// Visual rebuild anchored to December 21, 2026 (FX ₹92.40/USD). Modeled projections stay labeled.

export const FX_ANCHOR = {
  rateInrPerUsd: 92.40,
  dateLabel: 'December 21, 2026',
  methodologyNote:
    'FX anchored at ₹92.40 / USD (Dec 21, 2026). All loss and investment baselines are audited from primary public filings (World Bank GFDRR, IEA WEI 2026, Mordor Intelligence Aug 2026, PFC FY24–25, MoP RDSS, ICRA Jun 2026, PRS India TN Budget FY26–27). Reduction ranges and annual savings are transparent modeled projections; Chennai is modeled at 20% of TNPDCL load share (5,008–5,014 MW Jun 2026 peak vs. 21,724 MW TN record).'
};

export const FOUR_LEVEL_ANALYSIS = [
  {
    id: 'global',
    level: 'Global',
    shortLabel: 'Global',
    annualLossesDisplay: '~₹17.1 lakh Cr/yr',
    annualLossesSub: '$185B/yr lower-bound firm outage cost',
    annualLossesDetail:
      'World Bank GFDRR lower-bound developing & global firm power-outage cost: $38B utilization loss + $82B lost sales + $59B backup-gen opex + $6B backup-gen capex.',
    currentInvestmentDisplay: '₹50.82 lakh Cr/yr',
    currentInvestmentSub: '$550B/yr global grid capex (IEA WEI 2026)',
    currentInvestmentDetail:
      'IEA World Energy Investment 2026 tracks $550B/yr in global electricity grid investment; global ADMS software/services market stands at $4.31B (₹39,824 Cr) in 2026 (Mordor Aug 2026).',
    reductionPctDisplay: '~21.5%*',
    reductionRangeDisplay: '18–25% (Modeled)',
    reductionMid: 21.5,
    estimatedSavingsDisplay: '~₹3.68 lakh Cr/yr*',
    estimatedSavingsSub: 'Modeled annual value at 21.5% reduction',
    scaleHeights: { loss: 4.8, invest: 5.4, savings: 1.9 },
    leverageWhy:
      'Across heterogeneous global grids, software-only edge FLISR + DERMS captures 18–25% of avoidable outage and curtailment losses without waiting for multi-year copper reconductoring.',
    sourceIds: ['src-01', 'src-02', 'src-03']
  },
  {
    id: 'india',
    level: 'National (India)',
    shortLabel: 'India',
    annualLossesDisplay: '~₹1.54 lakh Cr/yr',
    annualLossesSub: '15.04% AT&C on ₹10,25,210 Cr revenue (PFC FY24–25)',
    annualLossesDetail:
      'PFC FY24–25: 15.04% All-India AT&C loss on ₹10,25,210 Cr revenue (13,34,905 MU sold), ₹6,47,210 Cr accumulated losses, ₹7,26,378 Cr debt, ₹2,40,992 Cr tariff subsidy, 112 receivable days. FY23–24 T&D loss hit 288.9 TWh (17.63%); 1.3M DTRs fail annually (~10% CEA avg, >20% northern states); peak demand hit 270.82 GW (May 2026).',
    currentInvestmentDisplay: '₹3,03,758 Cr',
    currentInvestmentSub: 'RDSS FY21–28 (₹97,631 Cr GBS)',
    currentInvestmentDetail:
      'MoP RDSS sanctions: ₹1.53L Cr loss reduction + ₹1.31L Cr smart metering (20.34 Cr meters sanctioned, 7.24 Cr live as of Jun 30, 2026). Pure IT/OT (₹3,999 Cr) + SCADA/DMS (₹2,627 Cr) represent only 2.34% of sanctions across 394 towns (text) / 396 (table sum).',
    reductionPctDisplay: '~26.5%*',
    reductionRangeDisplay: '23–30% (Modeled)',
    reductionMid: 26.5,
    estimatedSavingsDisplay: '~₹40,800 Cr/yr*',
    estimatedSavingsSub: 'Modeled annual recovery at 26.5% reduction',
    scaleHeights: { loss: 4.1, invest: 4.9, savings: 2.35 },
    leverageWhy:
      'India is spending ₹2.84L Cr on meters and wires but only 2.34% on IT/OT & SCADA intelligence—giving edge AI outsized leverage on DTR burnout prevention, FLISR, and audit-first NTL detection.',
    sourceIds: ['src-09', 'src-10', 'src-11', 'src-12', 'src-13']
  },
  {
    id: 'tamilnadu',
    level: 'State (Tamil Nadu)',
    shortLabel: 'Tamil Nadu',
    annualLossesDisplay: '~₹13,219 Cr/yr',
    annualLossesSub: '13.10% FY26 prov. AT&C (TNPDCL, ICRA Jun 2026)',
    annualLossesDetail:
      'ICRA Jun 2026: TNPDCL FY26 provisional AT&C at 13.10% on ₹1,00,906 Cr FY25 provisional operating income (net profit ~₹1,570 Cr, down from ₹2,073 Cr in FY25). Serves 7.71 lakh industrial consumers with ~29.8 GW RE installed; TN BESS Policy 2026 (Nov 2, 2026) mandates 2.5 GW / 10 GWh storage.',
    currentInvestmentDisplay: '₹15,176 Cr/yr',
    currentInvestmentSub: 'FY26–27 BE Energy (PRS India)',
    currentInvestmentDetail:
      'PRS India TN Budget Analysis 2026–27: ₹15,176 Cr Energy BE (including ₹5,000 Cr TNPDCL loss funding + ₹8,452 Cr domestic subsidy). Under RDSS, Tamil Nadu has 0 SCADA/DMS towns and only ₹3 Cr IT/OT sanctioned.',
    reductionPctDisplay: '~31.0%*',
    reductionRangeDisplay: '28–34% (Modeled)',
    reductionMid: 31.0,
    estimatedSavingsDisplay: '~₹4,100 Cr/yr*',
    estimatedSavingsSub: 'Modeled annual recovery at 31.0% reduction',
    scaleHeights: { loss: 3.4, invest: 3.85, savings: 2.75 },
    leverageWhy:
      'With ~29.8 GW renewables, a 2.5 GW / 10 GWh BESS mandate, and zero RDSS SCADA/DMS towns sanctioned, software-only edge DERMS + FLISR unlocks immediate state-level ROI.',
    sourceIds: ['src-11', 'src-15', 'src-16', 'src-17']
  },
  {
    id: 'chennai',
    level: 'City (Chennai)†',
    shortLabel: 'Chennai',
    annualLossesDisplay: '~₹2,640 Cr/yr',
    annualLossesSub: 'Modeled 20% load share of TNPDCL†',
    annualLossesDetail:
      'Modeled at 20% of TNPDCL load share: Chennai hit 5,008–5,014 MW peak demand in June 2026 against Tamil Nadu’s 21,724 MW all-time record (Jul 14, 2026), backed by 33,307 km LT and 2,005 km HT underground cabling.',
    currentInvestmentDisplay: '~₹3,035 Cr/yr',
    currentInvestmentSub: 'Pro-rata 20% metro grid & subsidy share†',
    currentInvestmentDetail:
      'Dense urban ring feeders, underground HT/LT cables, commercial IT/data-center corridors, and high-value industrial loads make Chennai the highest-density edge AI beachhead.',
    reductionPctDisplay: '~37.0%*',
    reductionRangeDisplay: '34–40% (Modeled)',
    reductionMid: 37.0,
    estimatedSavingsDisplay: '~₹975 Cr/yr*',
    estimatedSavingsSub: 'Modeled annual value at 37.0% reduction',
    scaleHeights: { loss: 2.9, invest: 3.25, savings: 3.1 },
    leverageWhy:
      'Dense underground ring topology (33,307 km LT + 2,005 km HT) and concentrated commercial/data-center loads give GRIDMIND’s 4,004-asset Chennai digital twin its highest leverage (34–40%).',
    sourceIds: ['src-15', 'src-16']
  }
];

export const GRIDMIND_MODULES = [
  {
    id: 'M1',
    code: 'M1',
    name: 'Predictive Thermal & Asset Health',
    tagline: 'Detects transformer degradation before thermal runaway',
    primaryMetric: '+60 min',
    primaryMetricLabel: 'Pre-fault warning lead time',
    secondaryMetrics: [
      { label: 'Automated Directives', value: '49 directives' },
      { label: 'Model Runtime', value: 'ONNX · SHA-256 Verified' },
      { label: 'Target Failure Mode', value: 'DTR Winding / Oil Hot-Spot' }
    ],
    summary:
      'Forecasts distribution transformer thermal stress 60 minutes ahead of failure, issuing 49 verified load-shedding and tap-adjustment directives before insulation breakdown occurs.'
  },
  {
    id: 'M2',
    code: 'M2',
    name: 'Autonomous FLISR Self-Healing',
    tagline: 'Isolates faults and restores unfaulted feeder sections',
    primaryMetric: '42.38 min',
    primaryMetricLabel: 'SAIDI saved per outage event',
    secondaryMetrics: [
      { label: 'False Positives', value: '0 / 4,004 assets' },
      { label: 'Autonomous Scope', value: '21 / 24 fault classes' },
      { label: 'Major Approval Gate', value: '3 / 24 human-in-loop' }
    ],
    summary:
      'Executes sub-second fault location, isolation, and service restoration across looped feeders—saving 42.38 minutes of SAIDI per event with zero false positives across 4,004 Greater Chennai assets.'
  },
  {
    id: 'M3',
    code: 'M3',
    name: 'Sub-Millisecond MILP DERMS & BESS',
    tagline: 'Zero-curtailment solar, EV, and storage dispatch',
    primaryMetric: '2.55 ms',
    primaryMetricLabel: 'MILP solver latency',
    secondaryMetrics: [
      { label: 'Peak Load Reduction', value: '-4.80%' },
      { label: 'Solar Curtailment', value: '0.00 kWh' },
      { label: 'ToU Economic Value', value: '$117.71 / cycle' }
    ],
    summary:
      'Solves mixed-integer linear dispatch in 2.55 ms—shaving peak demand by 4.80%, eliminating solar curtailment to 0.00 kWh, and capturing $117.71 ToU arbitrage aligned with Tamil Nadu’s 2.5 GW / 10 GWh BESS mandate.'
  },
  {
    id: 'M4',
    code: 'M4',
    name: 'Physics-Validated State Estimation',
    tagline: 'OpenDSS AC power-flow verification for stale GIS networks',
    primaryMetric: '-75.28%',
    primaryMetricLabel: 'IEEE 123-bus RMSE reduction',
    secondaryMetrics: [
      { label: 'IEEE 123-Bus RMSE', value: '0.00581 p.u.' },
      { label: 'IEEE 13-Bus RMSE', value: '0.00724 p.u. (-69.16%)' },
      { label: 'Physics Core', value: 'OpenDSS AC Power Flow' }
    ],
    summary:
      'Fuses real-time telemetry with OpenDSS AC power flow to cut voltage estimation error by 69.16% on IEEE 13-bus and 75.28% on IEEE 123-bus feeders—remaining resilient even on outdated utility GIS maps.'
  },
  {
    id: 'M5',
    code: 'M5',
    name: 'Audit-First NTL & Cyber FDI Shield',
    tagline: 'Catches revenue leakage and spoofing without remote cutoffs',
    primaryMetric: '3 / 3',
    primaryMetricLabel: 'NTL recall with 0 false positives',
    secondaryMetrics: [
      { label: 'Suspected NTL Isolated', value: '4.51% vs 9.92% AT&C' },
      { label: 'Remote Cutoff Policy', value: 'auto_disconnect: false' },
      { label: 'Cyber Spoof Defense', value: '422 FDI_LOCKOUT_ACTIVE' }
    ],
    summary:
      'Separates 4.51% suspected non-technical loss from 9.92% baseline AT&C with 3/3 recall and 0 false positives, while locking out False Data Injection (FDI) attacks without ever triggering politically risky auto-disconnects.'
  }
];

export const ENGINEERING_TRUST_BAR = [
  { metric: '564 / 564', label: 'Automated Tests Passing', detail: '0 failed · mypy --strict · 0 # type: ignore' },
  { metric: '8 / 8', label: 'SHA-256 ONNX Models', detail: 'Cryptographically verified edge runtime' },
  { metric: '4,004 / 4,004', label: 'Greater Chennai Assets', detail: '0 false positives · Live OpenDSS twin' },
  { metric: '120 / 120', label: '5-Suite Fault Matrix', detail: '24 destroyers · 21 Autonomous / 3 Major' }
];

export const COMPETITIVE_MATRIX = [
  {
    vendor: 'GE Vernova GridOS',
    category: 'incumbent',
    categoryLabel: 'Tier-1 Incumbent',
    edgeOnnx: 'No (Cloud / On-Prem)',
    softwareOnly: 'No (Legacy Hardware/SI)',
    physicsAc: 'Yes',
    openApi: 'Partial',
    telecomEdge: 'No',
    benchmarkNote: '>18% global ADMS share · $973M SW rev · >150M CMI/yr avoided · multi-year SI'
  },
  {
    vendor: 'Schneider EcoStruxure ADMS',
    category: 'incumbent',
    categoryLabel: 'Tier-1 Incumbent',
    edgeOnnx: 'No (Centralized)',
    softwareOnly: 'No (39% SI / HW Ecosystem)',
    physicsAc: 'Yes',
    openApi: 'Partial',
    telecomEdge: 'No',
    benchmarkNote: '75+ utilities / 70M cust. · Forrester TEI $21.8M 5-yr TCO ($8.5M SI) · 184% ROI'
  },
  {
    vendor: 'Siemens Spectrum / Gridscale X',
    category: 'incumbent',
    categoryLabel: 'Tier-1 Incumbent',
    edgeOnnx: 'Split (On-Prem / Cloud)',
    softwareOnly: 'No (Heavy SI)',
    physicsAc: 'Yes',
    openApi: 'Partial',
    telecomEdge: 'No',
    benchmarkNote: '>$1.81B SW segment · modular cloud transition but heavy legacy footprint'
  },
  {
    vendor: 'Hitachi Energy Network Manager',
    category: 'incumbent',
    categoryLabel: 'Tier-1 Incumbent',
    edgeOnnx: 'No (Central SCADA)',
    softwareOnly: 'No (Custom Lock-In)',
    physicsAc: 'Yes',
    openApi: 'Limited',
    telecomEdge: 'No',
    benchmarkNote: '140+ countries · deep control-center incumbent with bespoke integration costs'
  },
  {
    vendor: 'Oracle Utilities NMS',
    category: 'incumbent',
    categoryLabel: 'Tier-1 Incumbent',
    edgeOnnx: 'No (Enterprise Server)',
    softwareOnly: 'Partial (Heavy SI)',
    physicsAc: 'Yes',
    openApi: 'Partial',
    telecomEdge: 'No',
    benchmarkNote: '6/10 top US utilities · >61M customers · traditional utility IT procurement cycle'
  },
  {
    vendor: 'Karman (ex-Utilidata)',
    category: 'challenger',
    categoryLabel: 'AI / Edge Challenger',
    edgeOnnx: 'Yes (NVIDIA Jetson)',
    softwareOnly: 'No (Meter Silicon Lock-In)',
    physicsAc: 'Partial',
    openApi: 'Limited',
    telecomEdge: 'No',
    benchmarkNote: 'Rebranded Sep 2026 · $60.3M Series C · requires custom hardware in smart meters'
  },
  {
    vendor: 'Uplight / AutoGrid',
    category: 'challenger',
    categoryLabel: 'AI / Edge Challenger',
    edgeOnnx: 'No (Cloud VPP)',
    softwareOnly: 'Yes (Cloud SaaS)',
    physicsAc: 'No (Market Dispatch)',
    openApi: 'Yes',
    telecomEdge: 'No',
    benchmarkNote: 'Octopus Energy 2026 · 8 GW cloud VPP · no autonomous substation FLISR'
  },
  {
    vendor: 'Tapestry (Alphabet / X)',
    category: 'challenger',
    categoryLabel: 'AI / Edge Challenger',
    edgeOnnx: 'No (Cloud Twin)',
    softwareOnly: 'Yes (Cloud)',
    physicsAc: 'Yes (Planning)',
    openApi: 'Partial',
    telecomEdge: 'No',
    benchmarkNote: 'Cloud-first grid visualization & planning · not an offline-resilient edge controller'
  },
  {
    vendor: 'Bidgely + Grid4C',
    category: 'challenger',
    categoryLabel: 'AI / Edge Challenger',
    edgeOnnx: 'No (Cloud AMI)',
    softwareOnly: 'Yes (Cloud)',
    physicsAc: 'No',
    openApi: 'Yes',
    telecomEdge: 'No',
    benchmarkNote: 'Combined Mar 2025 · strong AMI disaggregation & NTL analytics · zero breaker control'
  },
  {
    vendor: 'GRIDMIND (on Ecrio FlexEDGE™)',
    category: 'gridmind',
    categoryLabel: 'Edge AI + Physics',
    edgeOnnx: 'Yes (8/8 SHA-256 ONNX)',
    softwareOnly: 'Yes (100% Software)',
    physicsAc: 'Yes (OpenDSS AC)',
    openApi: 'Yes (Open API)',
    telecomEdge: 'Yes (iota-e + 3GPP MCPTT)',
    benchmarkNote: 'All 5 pillars · zero proprietary HW · WAN-offline resilient · CEA 2026 sovereign edge'
  }
];

export const ECRIO_SYNERGY = {
  platformFacts: [
    'FlexIMS™ deployed across >100M devices globally',
    'FlexEDGE™ / iota-e ships native Flexible AI Model Plug-in (ONNX-based)',
    'Built-in Alert Management Engine, Connectivity Resilience & 3GPP MCPTT / VoNR / RCS',
    'Field SDKs: iota-dm (mobile) & iota-dg (smart-glasses)',
    'Certified OEMs: Intel Xeon / OpenVINO (Canonical K8s), Qualcomm Dragonwing QCS6490 (Edgecore MWC Mar 2026), Qualcomm AI 100 (Lanner Mar 2026), Dell PowerEdge XR8000, SEMPRE.ai, Airspan, Casa, Saviah',
    'India Defense & Sovereign Channel: Bengaluru partner ADTL (5G/LTE Network-in-a-Box)'
  ],
  empirical5gProof: {
    citation: 'MDPI Energies (August 2025) — Empirical IEC 61850 5G Substation Evaluation',
    meanLatencyMs: '8.5 ms mean latency',
    syncAccuracy: '14.3% IEEE 1588 sub-0.1 ms sync accuracy',
    takeaway:
      'Proves ultra-fast relay protection must remain wired locally while Private 5G/LTE ($6.8B Private 5G + $6.54B Private LTE in 2026) excels at FLISR coordination, DER telemetry, and 3GPP MCPTT approval—making local ONNX inference inside FlexEDGE™ architecturally mandatory.'
  },
  privateDiscomBeachheads: [
    'TPDDL (5.41% AT&C FY26)',
    'BYPL (5.83% AT&C FY26)',
    'BRPL (6.00% AT&C FY26)',
    'Torrent Power (₹1,200 Cr Dholera SIR smart grid)',
    'Adani Electricity · CESC · CPDL'
  ]
};

export const PRIMARY_SOURCES = [
  { id: 'src-01', num: '01', category: 'Global Market', title: 'IEA — World Energy Investment 2026 ($550B/yr global grid capex)', url: 'https://iea.blob.core.windows.net/assets/64594543-cf6e-4fd9-8238-d3cae35daf48/WorldEnergyInvestment2026.pdf' },
  { id: 'src-02', num: '02', category: 'Global Losses', title: 'World Bank / GFDRR — Lifelines: Power Outage Costs ($185B/yr lower-bound)', url: 'https://openknowledge.worldbank.org/bitstreams/91be6edc-ce92-5d83-ae04-3b8d287b470d/download' },
  { id: 'src-03', num: '03', category: 'ADMS Market', title: 'Mordor Intelligence (Aug 2026) — Global ADMS Market ($4.31B → $10.53B, 19.60% CAGR)', url: 'https://www.mordorintelligence.com/industry-reports/advanced-distribution-management-system-market' },
  { id: 'src-04', num: '04', category: 'ADMS Share', title: 'Global Market Insights (Nov 2026) — ADMS Competitive Share (Top 5 hold 67%)', url: 'https://www.gminsights.com/industry-analysis/advanced-distribution-management-system-market' },
  { id: 'src-05', num: '05', category: 'APAC DERMS', title: 'MarketsandMarkets (Sep 2026) — APAC DERMS & Edge Control ($789.8M → $2.38B, 24.3% CAGR)', url: 'https://www.marketsandmarkets.com/Market-Reports/geography/derms-architecture-and-edge-control-market/Asia-Pacific' },
  { id: 'src-06', num: '06', category: 'India DERMS', title: 'Meticulous Research (Oct 2026) — Global DERMS (India fastest country at 23.9% CAGR)', url: 'https://www.meticulousresearch.com/product/distributed-energy-resource-management-systems-market-6365' },
  { id: 'src-07', num: '07', category: 'Legacy TCO', title: 'Schneider Electric / Forrester TEI (Jul 2026) — EcoStruxure ADMS ($21.8M 5-yr TCO, 39% SI)', url: 'https://blog.se.com/energy-management-energy-efficiency/2026/07/03/unlocking-grid-efficiency-and-roi-findings-from-a-forrester-total-economic-impact-study-of-schneider-electrics-ecostruxure-adms-with-embedded-derms/' },
  { id: 'src-08', num: '08', category: 'Incumbent', title: 'GE Vernova — GridOS Advanced Distribution Management System', url: 'https://www.gevernova.com/software/products/gridos/advanced-distribution-management-system' },
  { id: 'src-09', num: '09', category: 'India DISCOMs', title: 'PFC — Report on Performance of Power Utilities 2024–25 (15.04% AT&C, ₹6.47L Cr losses)', url: 'https://cms.pfcindia.co.in/media/documents/Report%20on%20Performance%20of%20Power%20Utilities%202024-25.pdf' },
  { id: 'src-10', num: '10', category: 'RDSS', title: 'Ministry of Power — Revamped Distribution Sector Scheme (₹3,03,758 Cr)', url: 'https://rdss.powermin.gov.in/rdss' },
  { id: 'src-11', num: '11', category: 'RDSS IT/OT', title: 'Ministry of Power (Jul 2026) — RDSS Sanctions & SCADA/DMS Breakdown (2.34% IT/OT+SCADA)', url: 'https://powermin.gov.in/static/uploads/2026/07/f59419a881df9acc24bed8753f6d9fda.pdf' },
  { id: 'src-12', num: '12', category: 'Smart Meters', title: 'PIB India — Smart Meter Progress & Peak Demand Official Release', url: 'https://www.pib.gov.in/PressReleaseDetail.aspx?PRID=2297225&reg=3&lang=1' },
  { id: 'src-13', num: '13', category: 'DTR Failures', title: 'Prayas Energy Group — DT & Feeder Smart Metering Analysis (1.3M DTR failures/yr)', url: 'https://energy.prayaspune.org/power-perspectives/dt-feeder-smart-metering' },
  { id: 'src-14', num: '14', category: 'Cyber Law', title: 'CEA (Cyber Security in Power Sector) Regulations, 2026 (Effective Apr 1, 2027)', url: 'https://ccc-consultants.org/cea-cyber-security-regulations-2026/' },
  { id: 'src-15', num: '15', category: 'Tamil Nadu', title: 'ICRA (Jun 2026) — TNPDCL Credit Rating Rationale (13.10% FY26 prov. AT&C)', url: 'https://www.icra.in/Rating/ShowRationalReportFilePdfViewer/143852' },
  { id: 'src-16', num: '16', category: 'TN Budget', title: 'PRS India — Tamil Nadu Budget Analysis 2026–27 (₹15,176 Cr Energy BE)', url: 'https://prsindia.org/files/budget/budget_state/tamil-nadu/2026/Budget_Analysis_2026-27-TN.pdf' },
  { id: 'src-17', num: '17', category: 'TN BESS', title: 'Tamil Nadu BESS Policy 2026 (Nov 2, 2026 — 2.5 GW / 10 GWh Mandate)', url: 'https://goodenough.energy/tamil-nadu-bess-policy-2026/' },
  { id: 'src-18', num: '18', category: 'Ecrio Stack', title: 'Ecrio Inc. — FlexIMS™, FlexEDGE™ / iota-e, iota-dm & iota-dg Product Architecture', url: 'https://www.ecrio.com/products/' },
  { id: 'src-19', num: '19', category: '5G Latency', title: 'MDPI Energies (Aug 2025) — Empirical IEC 61850 5G Substation Latency (8.5 ms / 14.3% PTP)', url: 'https://www.mdpi.com/1996-1073/18/16/4387' },
  { id: 'src-20', num: '20', category: 'Data Centers', title: 'Uptime Institute — 2026 Annual Outage Analysis (57% >$100K, 20% >$1M)', url: 'https://datacenter.uptimeinstitute.com/rs/711-RIA-145/images/2026.AnnualOutageAnalysis.pdf' }
];
