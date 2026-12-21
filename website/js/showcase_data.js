// GRIDMIND × Ecrio Executive Showcase — audited single source of truth.
// All figures below are anchored to the verified briefing ledger (FX ₹92.40/USD, Dec 21, 2026).
// Modeled projections are explicitly flagged with isModeled: true.

export const FOUR_LEVEL_ANALYSIS = [
  {
    id: "global",
    label: "Global",
    rdgmLossInr: "~₹17.1 lakh Cr/yr",
    rdgmLossDetail: "$185B/yr lower-bound direct business power-outage cost (World Bank GFDRR)",
    investmentInr: "₹50.82 lakh Cr/yr",
    investmentDetail: "$550B/yr global grid capex (IEA WEI 2026); ₹39,824 Cr ($4.31B) ADMS (Mordor 2026)",
    reductionMid: 21.5,
    reductionRange: "~21.5% (18–25%)",
    savingsInr: "~₹3.68 lakh Cr/yr",
    isModeled: true,
    rationale: "Diluted across mature US/EU/Japan grids already running legacy ADMS and emerging rural grids lacking field sensors.",
    barNormalized: { loss: 1.0, invest: 1.0, savings: 0.215 }
  },
  {
    id: "india",
    label: "National (India)",
    rdgmLossInr: "~₹1.54 lakh Cr/yr",
    rdgmLossDetail: "15.04% AT&C loss on ₹10,25,210 Cr revenue (PFC FY24–25); ₹6,47,210 Cr accumulated DISCOM losses",
    investmentInr: "₹3,03,758 Cr",
    investmentDetail: "Ministry of Power RDSS outlay (FY21–28, ₹97,631 Cr Central GBS); 7.24 Cr smart meters live (Jun 2026)",
    reductionMid: 26.5,
    reductionRange: "~26.5% (23–30%)",
    savingsInr: "~₹40,800 Cr/yr",
    isModeled: true,
    rationale: "Strong upside from 7.24 Cr installed smart meters (20.34 Cr sanctioned), capped by rural feeders awaiting hardware through Mar 2028.",
    barNormalized: { loss: 0.78, invest: 0.65, savings: 0.265 }
  },
  {
    id: "tamilnadu",
    label: "State (Tamil Nadu)",
    rdgmLossInr: "~₹13,219 Cr/yr",
    rdgmLossDetail: "13.10% AT&C (FY26 prov., ICRA Jun 2026) on ₹1,00,906 Cr operating income (FY25 prov.)",
    investmentInr: "₹15,176 Cr/yr",
    investmentDetail: "TN FY26–27 BE Energy Budget (PRS India; incl. ₹5,000 Cr TNPDCL loss funding + ₹8,452 Cr domestic subsidy)",
    reductionMid: 31.0,
    reductionRange: "~31.0% (28–34%)",
    savingsInr: "~₹4,100 Cr/yr",
    isModeled: true,
    rationale: "India's largest industrial consumer base (7.71 lakh) + ~29.8 GW renewables + 2.5 GW / 10 GWh BESS mandate (Nov 2026), tempered by unmetered farm power.",
    barNormalized: { loss: 0.62, invest: 0.56, savings: 0.31 }
  },
  {
    id: "chennai",
    label: "City (Chennai)†",
    rdgmLossInr: "~₹2,640 Cr/yr",
    rdgmLossDetail: "Modeled 20% load share of TNPDCL (Chennai peaked at 5,008–5,014 MW vs. TN 21,724 MW record)",
    investmentInr: "~₹3,035 Cr/yr",
    investmentDetail: "Modeled 20% share of TN FY26–27 Energy Budget (33,307 km LT + 2,005 km HT UG cabling; 0 RDSS SCADA/DMS towns)",
    reductionMid: 37.0,
    reductionRange: "~37.0% (34–40%)",
    savingsInr: "~₹975 Cr/yr",
    isModeled: true,
    isCityModeled: true,
    rationale: "Dense urban feeders, 10:30 PM AC/IT/metro peak after solar drop-off, minimal agricultural subsidy distortion—maximum edge-AI ROI.",
    barNormalized: { loss: 0.48, invest: 0.44, savings: 0.37 }
  }
];

export const GRIDMIND_MODULES = [
  {
    id: "M1",
    name: "Thermal & Predictive Health",
    headline: "+60 min Pre-Fault Warning",
    metrics: ["+60 min lead time", "49 preventive directives", "30–40% industry AI failure cut"],
    detail: "Forecasts transformer oil/winding thermal runaway before breakdown—directly targeting India's 1.3 million annual distribution transformer burnouts.",
    onnxVerified: true
  },
  {
    id: "M2",
    name: "Autonomous FLISR Healing",
    headline: "42.38 min SAIDI Saved / Event",
    metrics: ["42.38 min SAIDI saved", "0 / 4,004 false positives", "120 / 120 faults detected"],
    detail: "Isolates faulted feeder sections and closes tie-switches automatically across 21 routine fault classes while escalating 3 major contingencies for operator approval.",
    onnxVerified: true
  },
  {
    id: "M3",
    name: "MILP DER & BESS Dispatch",
    headline: "2.55 ms Solve · 0.00 kWh Curtailment",
    metrics: ["2.55 ms MILP solve", "-4.80% peak shaving", "$117.71 verified ToU savings"],
    detail: "Co-optimizes rooftop solar, BESS, and EV loads under feeder thermal limits—ready for Tamil Nadu's 2.5 GW / 10 GWh BESS Policy (Nov 2026).",
    onnxVerified: true
  },
  {
    id: "M4",
    name: "Distribution Voltage State Estimation",
    headline: "-75.28% Voltage RMSE Reduction",
    metrics: ["-69.16% IEEE 13 (0.00724 p.u.)", "-75.28% IEEE 123 (0.00581 p.u.)", "OpenDSS AC power-flow"],
    detail: "Reconstructs low-voltage feeder states even where legacy GIS maps drift or 56% of distribution transformers remain unmetered.",
    onnxVerified: true
  },
  {
    id: "M5",
    name: "NTL Theft & FDI Cyber Lockout",
    headline: "3/3 Recall · 0 FP · auto_disconnect: false",
    metrics: ["4.51% NTL vs 9.92% AT&C", "3/3 recall, 0 false positives", "FDI_LOCKOUT_ACTIVE guard"],
    detail: "Separates commercial theft from technical line heat with audit-first governance (no political auto-cutoffs) and blocks False Data Injection cyber spoofing.",
    onnxVerified: true
  }
];

export const ENGINEERING_TRUST_BAR = [
  { value: "564 / 564", label: "Automated tests passing (0 failed, mypy --strict clean)" },
  { value: "8 / 8", label: "SHA-256-verified ONNX models running live" },
  { value: "4,004 / 4,004", label: "Greater Chennai assets verified (0 false positives)" },
  { value: "120 / 120", label: "5-suite × 24-destroyer matrix (3 Major / 21 Autonomous)" }
];

export const COMPETITIVE_MATRIX = [
  { vendor: "GridOS ADMS", parent: "GE Vernova", tier: "incumbent", flisr: "YES", derms: "YES", pdm: "Adjacent", voltage: "YES", ntl: "NO", edgeAi: "Cloud/microservices; >18% share ($973M SW)" },
  { vendor: "EcoStruxure ADMS", parent: "Schneider Electric", tier: "incumbent", flisr: "YES", derms: "YES", pdm: "Adjacent", voltage: "YES", ntl: "NO", edgeAi: "On-prem heavy; $21.8M 5-yr TEI TCO (39% SI)" },
  { vendor: "Spectrum Power / Gridscale X", parent: "Siemens", tier: "incumbent", flisr: "YES", derms: "YES", pdm: "Adjacent", voltage: "YES", ntl: "NO", edgeAi: "Split on-prem core + cloud SaaS (>$1.81B SW)" },
  { vendor: "Network Manager", parent: "Hitachi Energy", tier: "incumbent", flisr: "YES", derms: "YES", pdm: "Partial", voltage: "YES", ntl: "NO", edgeAi: "Control-room core; custom engineering lock-in" },
  { vendor: "Utilities NMS", parent: "Oracle Utilities", tier: "incumbent", flisr: "YES", derms: "YES", pdm: "Partial", voltage: "YES", ntl: "NO", edgeAi: "Hybrid/cloud; heavy GIS/CIS tuning (>61M cust.)" },
  { vendor: "Karman (ex-Utilidata)", parent: "Rebranded Sep 2026", tier: "challenger", flisr: "NO", derms: "Partial", pdm: "Partial", voltage: "Local", ntl: "NO", edgeAi: "Hardware-tied (NVIDIA Jetson embedded in meters)" },
  { vendor: "Uplight / AutoGrid", parent: "Octopus Energy (2026)", tier: "challenger", flisr: "NO", derms: "YES (VPP)", pdm: "NO", voltage: "Indirect", ntl: "NO", edgeAi: "Cloud SaaS VPP (8 GW flex); no OT FLISR" },
  { vendor: "Tapestry", parent: "Alphabet / X", tier: "challenger", flisr: "NO", derms: "Indirect", pdm: "Visual", voltage: "Planning", ntl: "NO", edgeAi: "Google Cloud co-dev; sovereignty friction" },
  { vendor: "Bidgely + Grid4C", parent: "Acquired Mar 2025", tier: "challenger", flisr: "NO", derms: "Partial", pdm: "Meter", voltage: "Load only", ntl: "YES (AMI)", edgeAi: "Cloud AMI SaaS; no closed-loop breaker control" },
  { vendor: "GRIDMIND", parent: "Open-API Edge Twin", tier: "gridmind", flisr: "YES (ONNX)", derms: "YES (MILP)", pdm: "YES (ONNX)", voltage: "YES (ONNX)", ntl: "YES (ONNX)", edgeAi: "100% Software-Only Edge AI · FlexEDGE™ Ready" }
];

export const ECRIO_SYNERGY = {
  stack: [
    { name: "FlexEDGE™ / iota-e", role: "Edge AI Workload Framework with native ONNX Model Plug-in, Alert Management Engine, and Connectivity Resilience (survives cloud/WAN outages)." },
    { name: "FlexIMS™ / 3GPP MCPTT", role: "Mission-critical VoNR, VoLTE, RCS, and Push-to-Talk powering 2-way human-in-the-loop approval for GRIDMIND's 3 Major contingencies." },
    { name: "iota-dm & iota-dg SDKs", role: "Mobile & smart-glasses HMI enabling field engineers to receive AI fault advisories and confirm switching commands with full audit logs." },
    { name: "Certified Hardware Partners", role: "Intel Xeon/OpenVINO (Canonical K8s), Qualcomm Dragonwing QCS6490 (Edgecore MWC 2026), Qualcomm AI 100 (Lanner), Dell XR8000, SEMPRE.ai, and ADTL India NIB." }
  ],
  marketDrivers: [
    { metric: "22.60% CAGR", label: "IT, telecom & hyperscale data centers — fastest-growing ADMS vertical (Mordor 2026)" },
    { metric: "$24.44B (2026)", label: "Global microgrid market; APAC fastest at 23.7% CAGR (Mordor Sep 2026)" },
    { metric: "57% >$100K · 20% >$1M", label: "Data-center major outage cost thresholds (Uptime Institute 2026); $2.3M/hr auto mfg downtime (Siemens)" },
    { metric: "8.5 ms 5G Latency", label: "MDPI Aug 2025 IEC 61850 substation test proves why ONNX inference MUST sit locally on FlexEDGE™" }
  ],
  commercialModels: [
    { title: "OEM Appliance Bundle", desc: "Pre-load GRIDMIND ONNX inside Edgecore (QCS6490), Lanner (AI 100), or ADTL India NIB boxes alongside iota-e as a turnkey Edge AI Microgrid appliance." },
    { title: "Workload Revenue-Share", desc: "Add GRIDMIND as a per-substation or per-MW recurring software SKU aligned cleanly with Ecrio's existing licensing & subscription model." },
    { title: "60–90 Day Shadow-Mode POC", desc: "Non-intrusive shadow pilot (auto_disconnect: false) at an Indian private DISCOM (Torrent Dholera SIR, TPDDL) or hyperscale DC microgrid." }
  ]
};

export const RDGM_FRONTS = [
  {
    id: "power",
    title: "Power · Outages",
    figure: "~47 min/day",
    unit: "urban outage",
    body: "State DISCOMs lose ~47 min/day urban and ~1.5 hrs/day rural supply (FY24–25) as peak demand hit 270.82 GW (May 2026)."
  },
  {
    id: "energy",
    title: "Energy · Leakage",
    figure: "288.9 TWh",
    unit: "Indian T&D losses",
    body: "17.63% of generation lost in Indian T&D (FY23–24); 15.04% All-India DISCOM AT&C loss (FY24–25)."
  },
  {
    id: "money",
    title: "Money · Bleeding",
    figure: "₹6,47,210 Cr",
    unit: "accumulated losses",
    body: "DISCOM losses and ₹7,26,378 Cr debt (Mar 2025); ~₹1.54 lakh Cr/yr leaked via AT&C."
  },
  {
    id: "assets",
    title: "Assets · Burnout",
    figure: "1.3 million",
    unit: "DTs burn out / yr",
    body: "India's distribution transformers fail at ~10% nationally (>20% in northern states) amid 18–24 month replacement lead times."
  }
];

export const CEA_REGULATIONS = {
  title: "CEA (Cyber Security in Power Sector) Regulations, 2026",
  effective: "Effective April 1, 2027",
  requirements: [
    "India data localization: AES-256 at rest, TLS 1.3 in transit",
    "Strict IT/OT isolation with passive-only Level 0–2 monitoring",
    "MFA jump-host vendor access",
    "6-hour incident reporting",
    "Annual CERT-In audits"
  ],
  gridmindFit: "GRIDMIND's local edge ONNX runtime keeps OT telemetry strictly on-premises—solving data sovereignty by design."
};

export const PRIMARY_SOURCES = [
  {
    n: 1,
    title: "IEA — World Energy Investment 2026",
    url: "https://iea.blob.core.windows.net/assets/64594543-cf6e-4fd9-8238-d3cae35daf48/WorldEnergyInvestment2026.pdf"
  },
  {
    n: 2,
    title: "World Bank / GFDRR — Business Costs of Unreliable Infrastructure",
    url: "https://openknowledge.worldbank.org/bitstreams/91be6edc-ce92-5d83-ae04-3b8d287b470d/download"
  },
  {
    n: 3,
    title: "Mordor Intelligence — ADMS Market Report, Aug 2026",
    url: "https://www.mordorintelligence.com/industry-reports/advanced-distribution-management-system-market"
  },
  {
    n: 4,
    title: "Global Market Insights — ADMS Market, Nov 2026",
    url: "https://www.gminsights.com/industry-analysis/advanced-distribution-management-system-market"
  },
  {
    n: 5,
    title: "MarketsandMarkets — APAC DERMS & Edge Control, Sep 2026",
    url: "https://www.marketsandmarkets.com/Market-Reports/geography/derms-architecture-and-edge-control-market/Asia-Pacific"
  },
  {
    n: 6,
    title: "Meticulous Research — DERMS Market, Oct 2026",
    url: "https://www.meticulousresearch.com/product/distributed-energy-resource-management-systems-market-6365"
  },
  {
    n: 7,
    title: "Schneider Electric — Forrester TEI EcoStruxure ADMS, Oct 2025",
    url: "https://blog.se.com/energy-management-energy-efficiency/2026/07/03/unlocking-grid-efficiency-and-roi-findings-from-a-forrester-total-economic-impact-study-of-schneider-electrics-ecostruxure-adms-with-embedded-derms/"
  },
  {
    n: 8,
    title: "GE Vernova — GridOS ADMS",
    url: "https://www.gevernova.com/software/products/gridos/advanced-distribution-management-system"
  },
  {
    n: 9,
    title: "PFC India — Report on Performance of Power Utilities 2024–25",
    url: "https://cms.pfcindia.co.in/media/documents/Report%20on%20Performance%20of%20Power%20Utilities%202024-25.pdf"
  },
  {
    n: 10,
    title: "Ministry of Power — RDSS Official Portal",
    url: "https://rdss.powermin.gov.in/rdss"
  },
  {
    n: 11,
    title: "Rajya Sabha Unstarred Q943 — Smart Meters & RDSS, Jul 2026",
    url: "https://powermin.gov.in/static/uploads/2026/07/f59419a881df9acc24bed8753f6d9fda.pdf"
  },
  {
    n: 12,
    title: "PIB PRID 2297225 — RDSS Works & SCADA/DMS, Aug 2026",
    url: "https://www.pib.gov.in/PressReleaseDetail.aspx?PRID=2297225&reg=3&lang=1"
  },
  {
    n: 13,
    title: "Prayas Energy Group — DT & Feeder Smart Metering, Oct 2026",
    url: "https://energy.prayaspune.org/power-perspectives/dt-feeder-smart-metering"
  },
  {
    n: 14,
    title: "CEA (Cyber Security in Power Sector) Regulations, 2026",
    url: "https://ccc-consultants.org/cea-cyber-security-regulations-2026/"
  },
  {
    n: 15,
    title: "ICRA — TNPDCL Rating Rationale, Jun 26, 2026",
    url: "https://www.icra.in/Rating/ShowRationalReportFilePdfViewer/143852"
  },
  {
    n: 16,
    title: "PRS India — Tamil Nadu Budget Analysis 2026–27",
    url: "https://prsindia.org/files/budget/budget_state/tamil-nadu/2026/Budget_Analysis_2026-27-TN.pdf"
  },
  {
    n: 17,
    title: "Tamil Nadu BESS Policy, 2026",
    url: "https://goodenough.energy/tamil-nadu-bess-policy-2026/"
  },
  {
    n: 18,
    title: "Ecrio Inc. — FlexEDGE™, iota-e & Edge AI Stack",
    url: "https://www.ecrio.com/products/"
  },
  {
    n: 19,
    title: "MDPI Energies — 5G for IEC 61850 Substations, Aug 2025",
    url: "https://www.mdpi.com/1996-1073/18/16/4387"
  },
  {
    n: 20,
    title: "Uptime Institute — Annual Outage Analysis 2026",
    url: "https://datacenter.uptimeinstitute.com/rs/711-RIA-145/images/2026.AnnualOutageAnalysis.pdf"
  }
];

export const SOURCES = PRIMARY_SOURCES;
