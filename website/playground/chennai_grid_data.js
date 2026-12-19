/*
 * GRIDMIND · Greater Chennai Power Grid Atlas
 * Static, grounded GeoJSON inventory for MapLibre GL JS.
 *
 * Datum: WGS 84 · Coordinates are [longitude, latitude].
 * Scope: Step 01 map foundation only (no live telemetry, graphs or chaos tools).
 */
(function () {
  'use strict';

  // ───────────────────────────────────────────────────────────────────────────
  // Shared coordinates
  // ───────────────────────────────────────────────────────────────────────────
  const C = {
    // Generation
    nctps: [80.3265, 13.2015],
    manali: [80.2640, 13.1665],

    // Bulk substations
    ambattur: [80.1545, 13.1143],
    perambur: [80.2253, 13.1075],
    koyambedu: [80.1983, 13.0683],
    mylapore: [80.2700, 13.0384],
    guindy: [80.2120, 13.0083],
    taramani: [80.2478, 12.9894],

    // Distribution yards (33/11 kV)
    avadi: [80.1018, 13.1149],
    ambatturInd: [80.1410, 13.0930],
    annaNagarEast: [80.2210, 13.0860],
    annaNagarWest: [80.1990, 13.0870],
    kilpauk: [80.2420, 13.0780],
    egmore: [80.2610, 13.0780],
    royapuram: [80.2940, 13.1150],
    tNagar: [80.2340, 13.0410],
    kodambakkam: [80.2210, 13.0500],
    porur: [80.1575, 13.0358],
    airportYard: [80.1750, 12.9775],
    adyar: [80.2565, 13.0067],
    velachery: [80.2205, 12.9780],
    saidapet: [80.2250, 13.0220],

    // Distributed energy resources & storage
    solar: [80.1650, 12.9610],
    omrSolar: [80.2450, 12.9270],
    wind: [80.3220, 13.2170],
    bessAmbattur: [80.1350, 13.1025],
    bessGuindy: [80.1950, 12.9985],
    bessAnnaNagar: [80.2070, 13.0970],

    // Priority city anchors
    rggh: [80.2785, 13.0805],
    apollo: [80.2510, 13.0630],
    miot: [80.1580, 13.0220],
    stanley: [80.2850, 13.1010],
    ambatturEstate: [80.1525, 13.0825],
    icf: [80.2380, 13.0980],
    guindyEstate: [80.1990, 13.0115],
    tidel: [80.2445, 12.9785],
    dlf: [80.1765, 13.0130],
    maa: [80.1805, 12.9941]
  };

  const METERED = 'Metered — Ecrio iota-e';
  const UNMETERED = 'Unmetered — M4 WLS';

  // ───────────────────────────────────────────────────────────────────────────
  // Geometry helpers
  // ───────────────────────────────────────────────────────────────────────────
  const M_PER_DEG_LAT = 110700;
  const M_PER_DEG_LNG = 111320 * Math.cos((13.07 * Math.PI) / 180);

  function round6(value) {
    return Math.round(value * 1e6) / 1e6;
  }

  function midpointAlong(points) {
    const lengths = [];
    let total = 0;
    for (let i = 1; i < points.length; i += 1) {
      const dx = (points[i][0] - points[i - 1][0]) * M_PER_DEG_LNG;
      const dy = (points[i][1] - points[i - 1][1]) * M_PER_DEG_LAT;
      const length = Math.hypot(dx, dy);
      lengths.push(length);
      total += length;
    }
    let remaining = total / 2;
    for (let i = 0; i < lengths.length; i += 1) {
      if (remaining <= lengths[i] || i === lengths.length - 1) {
        const fraction = lengths[i] === 0 ? 0 : remaining / lengths[i];
        return [
          round6(points[i][0] + (points[i + 1][0] - points[i][0]) * fraction),
          round6(points[i][1] + (points[i + 1][1] - points[i][1]) * fraction)
        ];
      }
      remaining -= lengths[i];
    }
    return points[0];
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Greater Chennai isolation mask
  // ───────────────────────────────────────────────────────────────────────────
  // Greater Chennai boundary — authentic official outer ring, refined for GRIDMIND.
  // Source: OpenStreetMap relation 1766358 via Nominatim
  //   "Chennai, Chennai Metropolitan Area, Chennai District, Tamil Nadu, India"
  //   https://nominatim.openstreetmap.org/search?q=Chennai%2CTamil+Nadu%2CIndia&format=json&polygon_geojson=1&limit=1
  // Raw outer ring: 550 coordinates (549 unique vertices).
  // Douglas-Peucker tolerance 0.0004° keeps the real jagged Bay of Bengal
  // coastline and municipal edge crisp: 255-coordinate closed ring (254 unique vertices).
  // Corridor unions added so every GRIDMIND asset sits cleanly inside the coastline:
  //   1. Ennore / NCTPS coastal pocket
  //   2. Avadi – Ambattur Industrial western corridor
  //   3. MAA Airport – Airport Solar south-west corridor
  // The official interior enclave cut-out is filled so the isolated city stays contiguous.
  const CHENNAI_BOUNDARY = [
    [80.133923, 13.044993],
    [80.139320, 13.044571],
    [80.139277, 13.042732],
    [80.138247, 13.041122],
    [80.141219, 13.038404],
    [80.144931, 13.036690],
    [80.146205, 13.033996],
    [80.147050, 13.033650],
    [80.146683, 13.032039],
    [80.145323, 13.031274],
    [80.144856, 13.021524],
    [80.147380, 13.020852],
    [80.147640, 13.017065],
    [80.148767, 13.016945],
    [80.149308, 13.017520],
    [80.151526, 13.016985],
    [80.155086, 13.013289],
    [80.157881, 13.013715],
    [80.159334, 13.015142],
    [80.161571, 13.014225],
    [80.161421, 13.011602],
    [80.160364, 13.011558],
    [80.160320, 13.010628],
    [80.159445, 13.010628],
    [80.159059, 13.006791],
    [80.163424, 13.006315],
    [80.163648, 13.003939],
    [80.160511, 12.998761],
    [80.161628, 12.995888],
    [80.155875, 12.980812],
    [80.154500, 12.974781],
    [80.155125, 12.965375],
    [80.158125, 12.957875],
    [80.159781, 12.956000],
    [80.164312, 12.953375],
    [80.172562, 12.952156],
    [80.181531, 12.954406],
    [80.185918, 12.956516],
    [80.187687, 12.958262],
    [80.192250, 12.957467],
    [80.191880, 12.956471],
    [80.190743, 12.956278],
    [80.190507, 12.954469],
    [80.192052, 12.954051],
    [80.191856, 12.951247],
    [80.193378, 12.951456],
    [80.193753, 12.949275],
    [80.195671, 12.949140],
    [80.194876, 12.946050],
    [80.193851, 12.943489],
    [80.191695, 12.941692],
    [80.186031, 12.941214],
    [80.185420, 12.938108],
    [80.191615, 12.936652],
    [80.191406, 12.935983],
    [80.192154, 12.935458],
    [80.195684, 12.933969],
    [80.195665, 12.931569],
    [80.194086, 12.931610],
    [80.194042, 12.930864],
    [80.195699, 12.930692],
    [80.194907, 12.925707],
    [80.195262, 12.924564],
    [80.197563, 12.923691],
    [80.196313, 12.918999],
    [80.197128, 12.917356],
    [80.194904, 12.912854],
    [80.194499, 12.909855],
    [80.214052, 12.909337],
    [80.212938, 12.891300],
    [80.210137, 12.879446],
    [80.207664, 12.875341],
    [80.211897, 12.863129],
    [80.213683, 12.860034],
    [80.217266, 12.856358],
    [80.216925, 12.853920],
    [80.218182, 12.852602],
    [80.232085, 12.851977],
    [80.236001, 12.858985],
    [80.249262, 12.856748],
    [80.251504, 12.876221],
    [80.252672, 12.878781],
    [80.259887, 12.938169],
    [80.262839, 12.955164],
    [80.262502, 12.956272],
    [80.268394, 12.983050],
    [80.276734, 13.012616],
    [80.280069, 13.035124],
    [80.280812, 13.046944],
    [80.282481, 13.057571],
    [80.286026, 13.057448],
    [80.287378, 13.062318],
    [80.294695, 13.079541],
    [80.301118, 13.090468],
    [80.303696, 13.096616],
    [80.303181, 13.098403],
    [80.298128, 13.100295],
    [80.297506, 13.101058],
    [80.302055, 13.116721],
    [80.299266, 13.122971],
    [80.296841, 13.124411],
    [80.298514, 13.129364],
    [80.297635, 13.130095],
    [80.297535, 13.131610],
    [80.300213, 13.143066],
    [80.304561, 13.142201],
    [80.307429, 13.149085],
    [80.312706, 13.167371],
    [80.315693, 13.174252],
    [80.318695, 13.188743],
    [80.328037, 13.194700],
    [80.331050, 13.199213],
    [80.331150, 13.204137],
    [80.326851, 13.217988],
    [80.332898, 13.234746],
    [80.330443, 13.234264],
    [80.327074, 13.235158],
    [80.323534, 13.232551],
    [80.317562, 13.231194],
    [80.317504, 13.229710],
    [80.313039, 13.220154],
    [80.306292, 13.211458],
    [80.304440, 13.211043],
    [80.300802, 13.211066],
    [80.300078, 13.212702],
    [80.298269, 13.213824],
    [80.297720, 13.217198],
    [80.293680, 13.220346],
    [80.289012, 13.221111],
    [80.285447, 13.226449],
    [80.283944, 13.227443],
    [80.276285, 13.226480],
    [80.273538, 13.226724],
    [80.270084, 13.224711],
    [80.268602, 13.224739],
    [80.266856, 13.223762],
    [80.267143, 13.222838],
    [80.270385, 13.220411],
    [80.272353, 13.215782],
    [80.269894, 13.203578],
    [80.266405, 13.203618],
    [80.256345, 13.205757],
    [80.249860, 13.206080],
    [80.249512, 13.198675],
    [80.239171, 13.199132],
    [80.238666, 13.196179],
    [80.228369, 13.197371],
    [80.229593, 13.195713],
    [80.230435, 13.192150],
    [80.231652, 13.189955],
    [80.231483, 13.184921],
    [80.229960, 13.184256],
    [80.228713, 13.185152],
    [80.227940, 13.184609],
    [80.221953, 13.186029],
    [80.219887, 13.181914],
    [80.220042, 13.180870],
    [80.223447, 13.180274],
    [80.223181, 13.177088],
    [80.217594, 13.178668],
    [80.214481, 13.177321],
    [80.213438, 13.177818],
    [80.213523, 13.180378],
    [80.210924, 13.179950],
    [80.210452, 13.175186],
    [80.208819, 13.174720],
    [80.206420, 13.174476],
    [80.202537, 13.176217],
    [80.201525, 13.176860],
    [80.201805, 13.178268],
    [80.200700, 13.179407],
    [80.199852, 13.176555],
    [80.198985, 13.175884],
    [80.199246, 13.174620],
    [80.198080, 13.173941],
    [80.194380, 13.175784],
    [80.191714, 13.175396],
    [80.190302, 13.167828],
    [80.190821, 13.166664],
    [80.193523, 13.164893],
    [80.192016, 13.163983],
    [80.191860, 13.159024],
    [80.194355, 13.158518],
    [80.194822, 13.156292],
    [80.185317, 13.147643],
    [80.183295, 13.146633],
    [80.179597, 13.148654],
    [80.178851, 13.148136],
    [80.177378, 13.149097],
    [80.176840, 13.148813],
    [80.177567, 13.146163],
    [80.176941, 13.146319],
    [80.177169, 13.142728],
    [80.178377, 13.139409],
    [80.176963, 13.137725],
    [80.170399, 13.142366],
    [80.168887, 13.142142],
    [80.167491, 13.139923],
    [80.166363, 13.135922],
    [80.165107, 13.134678],
    [80.163601, 13.135036],
    [80.161207, 13.140166],
    [80.153993, 13.141647],
    [80.150177, 13.139708],
    [80.138971, 13.140370],
    [80.132063, 13.139450],
    [80.124844, 13.137519],
    [80.114250, 13.133638],
    [80.107906, 13.130356],
    [80.100075, 13.124406],
    [80.094563, 13.117563],
    [80.092931, 13.112625],
    [80.093325, 13.107437],
    [80.094350, 13.105094],
    [80.098125, 13.101250],
    [80.103813, 13.098406],
    [80.110250, 13.096187],
    [80.134938, 13.090250],
    [80.144031, 13.086613],
    [80.153377, 13.080920],
    [80.161346, 13.079706],
    [80.160300, 13.078883],
    [80.160371, 13.073457],
    [80.162687, 13.071713],
    [80.163055, 13.069431],
    [80.162072, 13.067219],
    [80.163108, 13.066888],
    [80.163188, 13.064259],
    [80.161743, 13.062955],
    [80.161496, 13.050693],
    [80.162612, 13.047498],
    [80.161309, 13.045594],
    [80.160938, 13.041070],
    [80.150618, 13.041024],
    [80.150295, 13.039742],
    [80.148643, 13.041298],
    [80.146745, 13.041247],
    [80.146060, 13.046084],
    [80.149270, 13.046184],
    [80.149304, 13.048442],
    [80.153853, 13.048760],
    [80.153974, 13.050566],
    [80.149682, 13.050616],
    [80.149957, 13.052205],
    [80.151725, 13.052639],
    [80.154901, 13.052205],
    [80.154592, 13.062004],
    [80.149115, 13.063752],
    [80.149513, 13.062505],
    [80.148792, 13.053525],
    [80.142543, 13.053458],
    [80.139856, 13.052762],
    [80.139953, 13.048233],
    [80.135133, 13.048889],
    [80.133923, 13.044993],
  ];

  const WORLD_OUTER_RING = [
    [-180, -85],
    [180, -85],
    [180, 85],
    [-180, 85],
    [-180, -85]
  ];

  // GeoJSON right-hand rule: exterior ring CCW, Greater Chennai hole CW.
  const CHENNAI_HOLE = [...CHENNAI_BOUNDARY].reverse();

  const isolation = {
    type: 'FeatureCollection',
    features: [
      {
        type: 'Feature',
        id: 'chennai-isolation-mask',
        properties: { id: 'chennai-isolation-mask', kind: 'isolation_mask' },
        geometry: {
          type: 'Polygon',
          coordinates: [WORLD_OUTER_RING, CHENNAI_HOLE]
        }
      },
      {
        type: 'Feature',
        id: 'chennai-isolation-outline',
        properties: { id: 'chennai-isolation-outline', kind: 'isolation_outline' },
        geometry: {
          type: 'LineString',
          coordinates: CHENNAI_BOUNDARY
        }
      }
    ]
  };

  // ───────────────────────────────────────────────────────────────────────────
  // Asset definitions
  // ───────────────────────────────────────────────────────────────────────────
  const PLANT_DEFS = [
    {
      id: 'GM-PP-01',
      name: 'North Chennai Thermal Power Station',
      label: 'NCTPS · Ennore',
      category: 'power_plant',
      kindLabel: 'Thermal Power Plant',
      group: 'plants',
      icon: 'gm-plant',
      coords: C.nctps,
      voltage: '230 kV',
      capacity: '1,830 MW',
      sensorStatus: METERED,
      status: 'Synchronized',
      role: 'Bulk generation · Ennore coast',
      rank: 1
    },
    {
      id: 'GM-PP-02',
      name: 'Manali Cogen Plant',
      label: 'Manali Cogen',
      category: 'power_plant',
      kindLabel: 'Cogeneration Plant',
      group: 'plants',
      icon: 'gm-plant',
      coords: C.manali,
      voltage: '230 kV',
      capacity: '120 MW',
      sensorStatus: METERED,
      status: 'Synchronized',
      role: 'Industrial cogeneration · 230 kV injection',
      rank: 2
    }
  ];

  const BULK_DEFS = [
    {
      id: 'GM-BS-01',
      name: 'Ambattur 230/110 kV Substation',
      label: 'Ambattur 230',
      category: 'bulk_substation',
      kindLabel: 'Bulk Substation',
      group: 'bulk',
      icon: 'gm-bulk',
      coords: C.ambattur,
      voltage: '230/110 kV',
      capacity: '400 MVA',
      sensorStatus: METERED,
      status: 'In service',
      role: 'North-west bulk hub · 230 kV ring',
      rank: 3
    },
    {
      id: 'GM-BS-02',
      name: 'Perambur 110 kV Substation',
      label: 'Perambur 110',
      category: 'bulk_substation',
      kindLabel: 'Bulk Substation',
      group: 'bulk',
      icon: 'gm-bulk',
      coords: C.perambur,
      voltage: '110 kV',
      capacity: '160 MVA',
      sensorStatus: METERED,
      status: 'In service',
      role: 'North-central bulk hub · 110 kV ring',
      rank: 4
    },
    {
      id: 'GM-BS-03',
      name: 'Koyambedu 110 kV Substation',
      label: 'Koyambedu 110',
      category: 'bulk_substation',
      kindLabel: 'Bulk Substation',
      group: 'bulk',
      icon: 'gm-bulk',
      coords: C.koyambedu,
      voltage: '110 kV',
      capacity: '160 MVA',
      sensorStatus: METERED,
      status: 'In service',
      role: 'West-central bulk hub · 110 kV ring',
      rank: 5
    },
    {
      id: 'GM-BS-04',
      name: 'Mylapore 110 kV Substation',
      label: 'Mylapore 110',
      category: 'bulk_substation',
      kindLabel: 'Bulk Substation',
      group: 'bulk',
      icon: 'gm-bulk',
      coords: C.mylapore,
      voltage: '110 kV',
      capacity: '160 MVA',
      sensorStatus: METERED,
      status: 'In service',
      role: 'East-central bulk hub · 110 kV ring',
      rank: 6
    },
    {
      id: 'GM-BS-05',
      name: 'Guindy 230/110 kV Substation',
      label: 'Guindy 230',
      category: 'bulk_substation',
      kindLabel: 'Bulk Substation',
      group: 'bulk',
      icon: 'gm-bulk',
      coords: C.guindy,
      voltage: '230/110 kV',
      capacity: '400 MVA',
      sensorStatus: METERED,
      status: 'In service',
      role: 'South bulk hub · 230/110 kV corridor',
      rank: 7
    },
    {
      id: 'GM-BS-06',
      name: 'Taramani / OMR 110 kV Substation',
      label: 'Taramani 110',
      category: 'bulk_substation',
      kindLabel: 'Bulk Substation',
      group: 'bulk',
      icon: 'gm-bulk',
      coords: C.taramani,
      voltage: '110 kV',
      capacity: '160 MVA',
      sensorStatus: METERED,
      status: 'In service',
      role: 'OMR corridor bulk hub · 110 kV ring',
      rank: 8
    }
  ];

  const DIST_DEFS = [
    {
      id: 'GM-DX-01',
      name: 'Avadi 33/11 kV Yard',
      label: 'Avadi',
      coords: C.avadi,
      capacity: '16 MVA',
      sensorStatus: UNMETERED
    },
    {
      id: 'GM-DX-02',
      name: 'Ambattur Industrial 33/11 kV Yard',
      label: 'Ambattur Ind.',
      coords: C.ambatturInd,
      capacity: '20 MVA',
      sensorStatus: METERED
    },
    {
      id: 'GM-DX-03',
      name: 'Anna Nagar East 33/11 kV Yard',
      label: 'Anna Nagar E',
      coords: C.annaNagarEast,
      capacity: '16 MVA',
      sensorStatus: METERED
    },
    {
      id: 'GM-DX-04',
      name: 'Anna Nagar West 33/11 kV Yard',
      label: 'Anna Nagar W',
      coords: C.annaNagarWest,
      capacity: '16 MVA',
      sensorStatus: UNMETERED
    },
    {
      id: 'GM-DX-05',
      name: 'Kilpauk 33/11 kV Yard',
      label: 'Kilpauk',
      coords: C.kilpauk,
      capacity: '12 MVA',
      sensorStatus: UNMETERED
    },
    {
      id: 'GM-DX-06',
      name: 'Egmore 33/11 kV Yard',
      label: 'Egmore',
      coords: C.egmore,
      capacity: '20 MVA',
      sensorStatus: METERED
    },
    {
      id: 'GM-DX-07',
      name: 'Royapuram 33/11 kV Yard',
      label: 'Royapuram',
      coords: C.royapuram,
      capacity: '16 MVA',
      sensorStatus: UNMETERED
    },
    {
      id: 'GM-DX-08',
      name: 'T. Nagar 33/11 kV Yard',
      label: 'T. Nagar',
      coords: C.tNagar,
      capacity: '20 MVA',
      sensorStatus: METERED
    },
    {
      id: 'GM-DX-09',
      name: 'Kodambakkam 33/11 kV Yard',
      label: 'Kodambakkam',
      coords: C.kodambakkam,
      capacity: '16 MVA',
      sensorStatus: UNMETERED
    },
    {
      id: 'GM-DX-10',
      name: 'Porur 33/11 kV Yard',
      label: 'Porur',
      coords: C.porur,
      capacity: '16 MVA',
      sensorStatus: UNMETERED
    },
    {
      id: 'GM-DX-11',
      name: 'Chennai Airport (MAA) 33/11 kV Yard',
      label: 'MAA Airport',
      coords: C.airportYard,
      capacity: '20 MVA',
      sensorStatus: METERED
    },
    {
      id: 'GM-DX-12',
      name: 'Adyar 33/11 kV Yard',
      label: 'Adyar',
      coords: C.adyar,
      capacity: '16 MVA',
      sensorStatus: METERED
    },
    {
      id: 'GM-DX-13',
      name: 'Velachery 33/11 kV Yard',
      label: 'Velachery',
      coords: C.velachery,
      capacity: '16 MVA',
      sensorStatus: UNMETERED
    },
    {
      id: 'GM-DX-14',
      name: 'Saidapet 33/11 kV Yard',
      label: 'Saidapet',
      coords: C.saidapet,
      capacity: '16 MVA',
      sensorStatus: UNMETERED
    }
  ].map((def, index) => ({
    ...def,
    category: 'distribution_xfm',
    kindLabel: 'Distribution Transformer Yard',
    group: 'distribution',
    icon: 'gm-xfm',
    voltage: '33/11 kV',
    status: 'In service',
    role: '33 kV primary / 11 kV secondary distribution',
    rank: 25 + index
  }));

  const DER_DEFS = [
    {
      id: 'GM-DER-01',
      name: 'Airport Solar PV Farm',
      label: 'MAA Solar Farm',
      coords: C.solar,
      icon: 'gm-solar',
      kindLabel: 'Solar PV Farm',
      voltage: '11 kV',
      capacity: '28 MWp',
      sensorStatus: METERED,
      status: 'Generating',
      role: 'Ground-mounted solar · Airport corridor'
    },
    {
      id: 'GM-DER-02',
      name: 'OMR Rooftop PV Hub',
      label: 'OMR Rooftop PV',
      coords: C.omrSolar,
      icon: 'gm-solar',
      kindLabel: 'Rooftop Solar Hub',
      voltage: '11 kV',
      capacity: '12 MWp',
      sensorStatus: UNMETERED,
      status: 'Generating',
      role: 'Distributed rooftop solar · OMR IT corridor'
    },
    {
      id: 'GM-DER-03',
      name: 'Ennore Coastal Wind Array',
      label: 'Ennore Wind · 65 m',
      coords: C.wind,
      icon: 'gm-wind',
      kindLabel: 'Coastal Wind Array',
      voltage: '11 kV',
      capacity: '45 MW',
      sensorStatus: METERED,
      status: 'Generating',
      role: 'Five-turbine coastal array · Ennore'
    },
    {
      id: 'GM-BES-01',
      name: 'Ambattur Containerized BESS',
      label: 'BESS · Ambattur',
      coords: C.bessAmbattur,
      icon: 'gm-bess',
      kindLabel: 'Battery Energy Storage',
      voltage: '11 kV',
      capacity: '20 MW / 40 MWh',
      sensorStatus: METERED,
      status: 'Standby',
      role: 'Grid-scale storage · Ambattur load pocket'
    },
    {
      id: 'GM-BES-02',
      name: 'Guindy Containerized BESS',
      label: 'BESS · Guindy',
      coords: C.bessGuindy,
      icon: 'gm-bess',
      kindLabel: 'Battery Energy Storage',
      voltage: '11 kV',
      capacity: '20 MW / 40 MWh',
      sensorStatus: METERED,
      status: 'Standby',
      role: 'Grid-scale storage · Guindy industrial pocket'
    },
    {
      id: 'GM-BES-03',
      name: 'Anna Nagar Containerized BESS',
      label: 'BESS · Anna Nagar',
      coords: C.bessAnnaNagar,
      icon: 'gm-bess',
      kindLabel: 'Battery Energy Storage',
      voltage: '11 kV',
      capacity: '10 MW / 20 MWh',
      sensorStatus: UNMETERED,
      status: 'Standby',
      role: 'Grid-scale storage · Anna Nagar pocket'
    }
  ].map((def, index) => ({
    ...def,
    category: 'der',
    group: 'der',
    rank: 9 + index
  }));

  const LANDMARK_DEFS = [
    {
      id: 'GM-LM-01',
      name: 'Rajiv Gandhi Government General Hospital',
      label: 'Rajiv Gandhi GH',
      coords: C.rggh,
      kindLabel: 'Priority Hospital',
      icon: 'gm-hospital',
      capacity: '6.5 MVA'
    },
    {
      id: 'GM-LM-02',
      name: 'Apollo Hospitals, Greams Road',
      label: 'Apollo Greams Rd',
      coords: C.apollo,
      kindLabel: 'Priority Hospital',
      icon: 'gm-hospital',
      capacity: '4.2 MVA'
    },
    {
      id: 'GM-LM-03',
      name: 'MIOT International, Porur',
      label: 'MIOT Porur',
      coords: C.miot,
      kindLabel: 'Priority Hospital',
      icon: 'gm-hospital',
      capacity: '3.8 MVA'
    },
    {
      id: 'GM-LM-04',
      name: 'Stanley Medical College Hospital',
      label: 'Stanley Medical',
      coords: C.stanley,
      kindLabel: 'Priority Hospital',
      icon: 'gm-hospital',
      capacity: '4.6 MVA'
    },
    {
      id: 'GM-LM-05',
      name: 'Ambattur Industrial Estate',
      label: 'Ambattur Industrial',
      coords: C.ambatturEstate,
      kindLabel: 'Industrial Priority Anchor',
      icon: 'gm-industry',
      capacity: '48 MVA'
    },
    {
      id: 'GM-LM-06',
      name: 'Integral Coach Factory (ICF), Perambur',
      label: 'ICF Perambur',
      coords: C.icf,
      kindLabel: 'Industrial Priority Anchor',
      icon: 'gm-industry',
      capacity: '22 MVA'
    },
    {
      id: 'GM-LM-07',
      name: 'Guindy Industrial Estate',
      label: 'Guindy Industrial',
      coords: C.guindyEstate,
      kindLabel: 'Industrial Priority Anchor',
      icon: 'gm-industry',
      capacity: '36 MVA'
    },
    {
      id: 'GM-LM-08',
      name: 'Tidel Park, OMR',
      label: 'Tidel Park OMR',
      coords: C.tidel,
      kindLabel: 'IT Corridor Anchor',
      icon: 'gm-it',
      capacity: '28 MVA'
    },
    {
      id: 'GM-LM-09',
      name: 'DLF Cybercity, Ramapuram',
      label: 'DLF Cybercity',
      coords: C.dlf,
      kindLabel: 'IT Corridor Anchor',
      icon: 'gm-it',
      capacity: '24 MVA'
    },
    {
      id: 'GM-LM-10',
      name: 'Chennai International Airport (MAA)',
      label: 'Chennai Airport',
      coords: C.maa,
      kindLabel: 'Airport Priority Anchor',
      icon: 'gm-airport',
      capacity: '18 MVA'
    }
  ].map((def, index) => ({
    ...def,
    category: 'landmark',
    group: 'landmarks',
    voltage: '11 kV',
    sensorStatus: UNMETERED,
    status: 'Priority load',
    role: 'Priority city anchor · 11 kV distribution',
    rank: 15 + index
  }));

  const ALL_ASSET_DEFS = [
    ...PLANT_DEFS,
    ...BULK_DEFS,
    ...DIST_DEFS,
    ...DER_DEFS,
    ...LANDMARK_DEFS
  ];

  function pointFeature(def) {
    const { coords, ...properties } = def;
    const coordinates = [coords[0], coords[1]];
    return {
      type: 'Feature',
      id: def.id,
      properties: {
        ...properties,
        id: def.id,
        assetId: def.id,
        lng: coordinates[0],
        lat: coordinates[1]
      },
      geometry: { type: 'Point', coordinates }
    };
  }

  const assets = {
    type: 'FeatureCollection',
    features: ALL_ASSET_DEFS.map(pointFeature)
  };

  // ───────────────────────────────────────────────────────────────────────────
  // Detailed 3D extrusion footprints
  // Each part is a real [lng, lat] polygon with height in metres.
  // ───────────────────────────────────────────────────────────────────────────
  let footprintSequence = 0;

  function rectFeature(assetId, group, part, center, dxM, dyM, widthM, heightM, elevationM, rotationDeg) {
    const [centerLng, centerLat] = center;
    const rotation = ((rotationDeg || 0) * Math.PI) / 180;
    const cos = Math.cos(rotation);
    const sin = Math.sin(rotation);
    const halfW = widthM / 2;
    const halfH = heightM / 2;

    const localCorners = [
      [-halfW, -halfH],
      [halfW, -halfH],
      [halfW, halfH],
      [-halfW, halfH],
      [-halfW, -halfH]
    ];

    const ring = localCorners.map(([lx, ly]) => {
      const rx = dxM + lx * cos - ly * sin;
      const ry = dyM + lx * sin + ly * cos;
      return [
        round6(centerLng + rx / M_PER_DEG_LNG),
        round6(centerLat + ry / M_PER_DEG_LAT)
      ];
    });

    footprintSequence += 1;
    return {
      type: 'Feature',
      id: footprintSequence,
      properties: {
        assetId,
        group,
        part,
        height: elevationM,
        base: 0
      },
      geometry: {
        type: 'Polygon',
        coordinates: [ring]
      }
    };
  }

  function bulkSite(assetId, center) {
    return [
      rectFeature(assetId, 'bulk', 'Control & protection house', center, -170, -112, 112, 58, 16, 0),
      rectFeature(assetId, 'bulk', 'Transformer bay A', center, -104, 8, 64, 62, 14, 0),
      rectFeature(assetId, 'bulk', 'Transformer bay B', center, 0, 8, 64, 62, 14, 0),
      rectFeature(assetId, 'bulk', 'Transformer bay C', center, 104, 8, 64, 62, 14, 0),
      rectFeature(assetId, 'bulk', 'Busbar gantry', center, 0, -56, 360, 22, 11, 0),
      rectFeature(assetId, 'bulk', 'Switchyard gantry', center, 0, 122, 420, 44, 12, 0)
    ];
  }

  function distributionSite(assetId, center) {
    return [
      rectFeature(assetId, 'distribution', '11 kV transformer block', center, -58, 14, 110, 74, 12, 0),
      rectFeature(assetId, 'distribution', 'Control kiosk', center, 82, 42, 54, 42, 10, 0),
      rectFeature(assetId, 'distribution', 'Feeder gantry', center, 44, -62, 132, 28, 9, 0)
    ];
  }

  function bessSite(assetId, center) {
    return [
      rectFeature(assetId, 'der', 'Battery container bank', center, -38, 0, 132, 52, 8, 0),
      rectFeature(assetId, 'der', 'Power conversion system', center, 76, 24, 52, 38, 10, 0),
      rectFeature(assetId, 'der', 'Step-up transformer', center, 76, -42, 38, 30, 7, 0)
    ];
  }

  function buildFootprints() {
    const features = [];

    // North Chennai Thermal Power Station · coastal generating campus
    features.push(
      rectFeature('GM-PP-01', 'plants', 'Turbine hall', C.nctps, -80, -38, 200, 90, 28, -6),
      rectFeature('GM-PP-01', 'plants', 'Boiler block', C.nctps, 62, 18, 142, 102, 42, -6),
      rectFeature('GM-PP-01', 'plants', 'Twin flue stack A', C.nctps, 112, 96, 26, 26, 85, 0),
      rectFeature('GM-PP-01', 'plants', 'Twin flue stack B', C.nctps, 78, 122, 26, 26, 85, 0),
      rectFeature('GM-PP-01', 'plants', 'Coal handling yard', C.nctps, -158, 82, 114, 52, 12, -6),
      rectFeature('GM-PP-01', 'plants', 'Switchyard gantry', C.nctps, 186, -46, 66, 140, 10, -6)
    );

    // Manali Cogeneration Plant
    features.push(
      rectFeature('GM-PP-02', 'plants', 'Turbine hall', C.manali, -48, -22, 150, 84, 22, 12),
      rectFeature('GM-PP-02', 'plants', 'Boiler house', C.manali, 58, 26, 92, 78, 32, 12),
      rectFeature('GM-PP-02', 'plants', 'Flue stack', C.manali, 128, 54, 22, 22, 58, 0),
      rectFeature('GM-PP-02', 'plants', 'Switchyard', C.manali, 116, -62, 56, 92, 10, 12)
    );

    // Six bulk substations
    features.push(...bulkSite('GM-BS-01', C.ambattur));
    features.push(...bulkSite('GM-BS-02', C.perambur));
    features.push(...bulkSite('GM-BS-03', C.koyambedu));
    features.push(...bulkSite('GM-BS-04', C.mylapore));
    features.push(...bulkSite('GM-BS-05', C.guindy));
    features.push(...bulkSite('GM-BS-06', C.taramani));

    // Fourteen distribution yards
    features.push(...distributionSite('GM-DX-01', C.avadi));
    features.push(...distributionSite('GM-DX-02', C.ambatturInd));
    features.push(...distributionSite('GM-DX-03', C.annaNagarEast));
    features.push(...distributionSite('GM-DX-04', C.annaNagarWest));
    features.push(...distributionSite('GM-DX-05', C.kilpauk));
    features.push(...distributionSite('GM-DX-06', C.egmore));
    features.push(...distributionSite('GM-DX-07', C.royapuram));
    features.push(...distributionSite('GM-DX-08', C.tNagar));
    features.push(...distributionSite('GM-DX-09', C.kodambakkam));
    features.push(...distributionSite('GM-DX-10', C.porur));
    features.push(...distributionSite('GM-DX-11', C.airportYard));
    features.push(...distributionSite('GM-DX-12', C.adyar));
    features.push(...distributionSite('GM-DX-13', C.velachery));
    features.push(...distributionSite('GM-DX-14', C.saidapet));

    // Airport Solar PV Farm · parallel ground-mounted panel rows
    for (let row = 0; row < 8; row += 1) {
      features.push(
        rectFeature(
          'GM-DER-01',
          'der',
          `PV array row ${row + 1}`,
          C.solar,
          0,
          70 - row * 19,
          200,
          11,
          4.5,
          0
        )
      );
    }
    features.push(
      rectFeature('GM-DER-01', 'der', 'Inverter & substation kiosk', C.solar, 132, 62, 42, 30, 9, 0)
    );

    // OMR Rooftop PV Hub · three rooftop blocks
    features.push(
      rectFeature('GM-DER-02', 'der', 'Rooftop block A', C.omrSolar, -58, 2, 84, 58, 10, 8),
      rectFeature('GM-DER-02', 'der', 'Rooftop block B', C.omrSolar, 42, -34, 72, 50, 13, 8),
      rectFeature('GM-DER-02', 'der', 'Rooftop block C', C.omrSolar, 42, 46, 62, 42, 8, 8)
    );

    // Ennore Coastal Wind Array · five 65 m turbine towers
    const windOffsets = [
      [-156, 8],
      [-78, 38],
      [0, 52],
      [78, 38],
      [156, 8]
    ];
    windOffsets.forEach(([dx, dy], index) => {
      features.push(
        rectFeature('GM-DER-03', 'der', `Turbine tower ${index + 1}`, C.wind, dx, dy, 18, 18, 65, 0)
      );
    });
    features.push(
      rectFeature('GM-DER-03', 'der', 'Collector substation', C.wind, 0, -42, 38, 26, 8, 0)
    );

    // Containerized BESS yards
    features.push(...bessSite('GM-BES-01', C.bessAmbattur));
    features.push(...bessSite('GM-BES-02', C.bessGuindy));
    features.push(...bessSite('GM-BES-03', C.bessAnnaNagar));

    return {
      type: 'FeatureCollection',
      features
    };
  }

  const footprints = buildFootprints();

  // ───────────────────────────────────────────────────────────────────────────
  // Multi-voltage network routes
  // ───────────────────────────────────────────────────────────────────────────
  function route(id, voltage, kind, from, to, name, points) {
    return {
      type: 'Feature',
      id,
      properties: { id, routeId: id, voltage, kind, from, to, name },
      geometry: { type: 'LineString', coordinates: points }
    };
  }

  const routes = [
    // 230 kV bulk transmission trunks
    route('F-230-01', '230', 'Bulk trunk', 'GM-PP-01', 'GM-PP-02', 'Ennore – Manali 230 kV', [
      C.nctps, [80.3125, 13.1910], [80.2960, 13.1830], [80.2790, 13.1765], C.manali
    ]),
    route('F-230-02', '230', 'Bulk trunk', 'GM-PP-01', 'GM-BS-01', 'Ennore – Ambattur 230 kV', [
      C.nctps, [80.2960, 13.1870], [80.2580, 13.1800], [80.2200, 13.1600], [80.1870, 13.1350], C.ambattur
    ]),
    route('F-230-03', '230', 'Bulk trunk', 'GM-PP-01', 'GM-BS-02', 'Ennore – Perambur 230 kV', [
      C.nctps, [80.3050, 13.1750], [80.2850, 13.1500], [80.2590, 13.1280], [80.2390, 13.1135], C.perambur
    ]),
    route('F-230-04', '230', 'Bulk trunk', 'GM-PP-01', 'GM-BS-05', 'Ennore – Guindy 230 kV', [
      C.nctps, [80.3020, 13.1750], [80.2820, 13.1470], [80.2670, 13.1170],
      [80.2540, 13.0870], [80.2450, 13.0560], [80.2300, 13.0260], C.guindy
    ]),
    route('F-230-05', '230', 'Bulk trunk', 'GM-PP-02', 'GM-BS-01', 'Manali – Ambattur 230 kV', [
      C.manali, [80.2410, 13.1530], [80.2050, 13.1400], [80.1760, 13.1270], C.ambattur
    ]),
    route('F-230-06', '230', 'Bulk trunk', 'GM-PP-02', 'GM-BS-02', 'Manali – Perambur 230 kV', [
      C.manali, [80.2490, 13.1440], [80.2370, 13.1250], C.perambur
    ]),
    route('F-230-07', '230', 'Bulk trunk', 'GM-PP-02', 'GM-BS-05', 'Manali – Guindy 230 kV', [
      C.manali, [80.2730, 13.1460], [80.2860, 13.1180], [80.2790, 13.0930],
      [80.2660, 13.0680], [80.2550, 13.0430], [80.2360, 13.0230], C.guindy
    ]),
    route('F-230-08', '230', 'Bulk ring', 'GM-BS-01', 'GM-BS-05', 'Ambattur – Guindy 230 kV', [
      C.ambattur, [80.1540, 13.0920], [80.1680, 13.0780], [80.1680, 13.0600],
      [80.1650, 13.0500], [80.1650, 13.0350], [80.1660, 13.0150],
      [80.1840, 12.9970], [80.2020, 13.0000], C.guindy
    ]),

    // 110 kV Greater Chennai ring bus
    route('F-110-01', '110', 'Ring bus', 'GM-BS-01', 'GM-BS-02', 'Ambattur – Perambur 110 kV', [
      C.ambattur, [80.1735, 13.1235], [80.1960, 13.1245], [80.2130, 13.1185], C.perambur
    ]),
    route('F-110-02', '110', 'Ring bus', 'GM-BS-02', 'GM-BS-04', 'Perambur – Mylapore 110 kV', [
      C.perambur, [80.2440, 13.1000], [80.2560, 13.0910], [80.2680, 13.0720], [80.2720, 13.0540], C.mylapore
    ]),
    route('F-110-03', '110', 'Ring bus', 'GM-BS-04', 'GM-BS-06', 'Mylapore – Taramani 110 kV', [
      C.mylapore, [80.2730, 13.0210], [80.2670, 13.0050], [80.2570, 12.9935], C.taramani
    ]),
    route('F-110-04', '110', 'Ring bus', 'GM-BS-06', 'GM-BS-05', 'Taramani – Guindy 110 kV', [
      C.taramani, [80.2350, 12.9920], [80.2220, 12.9995], C.guindy
    ]),
    route('F-110-05', '110', 'Ring bus', 'GM-BS-05', 'GM-BS-03', 'Guindy – Koyambedu 110 kV', [
      C.guindy, [80.2050, 13.0225], [80.1960, 13.0445], C.koyambedu
    ]),
    route('F-110-06', '110', 'Ring bus', 'GM-BS-03', 'GM-BS-01', 'Koyambedu – Ambattur 110 kV', [
      C.koyambedu, [80.1830, 13.0790], [80.1670, 13.0950], C.ambattur
    ]),

    // 33 kV primary distribution feeders · bulk hubs to all 14 yards
    route('F-33-01', '33', 'Primary feeder', 'GM-BS-01', 'GM-DX-01', 'Ambattur – Avadi 33 kV', [
      C.ambattur, [80.1300, 13.1170], C.avadi
    ]),
    route('F-33-02', '33', 'Primary feeder', 'GM-BS-01', 'GM-DX-02', 'Ambattur – Ambattur Industrial 33 kV', [
      C.ambattur, [80.1490, 13.1030], C.ambatturInd
    ]),
    route('F-33-03', '33', 'Primary feeder', 'GM-BS-01', 'GM-DX-04', 'Ambattur – Anna Nagar West 33 kV', [
      C.ambattur, [80.1680, 13.1010], [80.1840, 13.0910], C.annaNagarWest
    ]),
    route('F-33-04', '33', 'Primary feeder', 'GM-BS-02', 'GM-DX-03', 'Perambur – Anna Nagar East 33 kV', [
      C.perambur, [80.2260, 13.0970], C.annaNagarEast
    ]),
    route('F-33-05', '33', 'Primary feeder', 'GM-BS-02', 'GM-DX-05', 'Perambur – Kilpauk 33 kV', [
      C.perambur, [80.2290, 13.0970], [80.2360, 13.0870], C.kilpauk
    ]),
    route('F-33-06', '33', 'Primary feeder', 'GM-BS-02', 'GM-DX-06', 'Perambur – Egmore 33 kV', [
      C.perambur, [80.2430, 13.1050], [80.2550, 13.0910], C.egmore
    ]),
    route('F-33-07', '33', 'Primary feeder', 'GM-BS-02', 'GM-DX-07', 'Perambur – Royapuram 33 kV', [
      C.perambur, [80.2520, 13.1150], [80.2750, 13.1205], C.royapuram
    ]),
    route('F-33-08', '33', 'Primary feeder', 'GM-BS-03', 'GM-DX-08', 'Koyambedu – T. Nagar 33 kV', [
      C.koyambedu, [80.2110, 13.0600], [80.2230, 13.0500], C.tNagar
    ]),
    route('F-33-09', '33', 'Primary feeder', 'GM-BS-03', 'GM-DX-09', 'Koyambedu – Kodambakkam 33 kV', [
      C.koyambedu, [80.2070, 13.0590], C.kodambakkam
    ]),
    route('F-33-10', '33', 'Primary feeder', 'GM-BS-03', 'GM-DX-10', 'Koyambedu – Porur 33 kV', [
      C.koyambedu, [80.1820, 13.0590], [80.1680, 13.0470], C.porur
    ]),
    route('F-33-11', '33', 'Primary feeder', 'GM-BS-05', 'GM-DX-11', 'Guindy – Chennai Airport 33 kV', [
      C.guindy, [80.2020, 12.9850], [80.1850, 12.9750], C.airportYard
    ]),
    route('F-33-12', '33', 'Primary feeder', 'GM-BS-05', 'GM-DX-13', 'Guindy – Velachery 33 kV', [
      C.guindy, [80.2140, 12.9945], C.velachery
    ]),
    route('F-33-13', '33', 'Primary feeder', 'GM-BS-05', 'GM-DX-14', 'Guindy – Saidapet 33 kV', [
      C.guindy, [80.2135, 13.0185], C.saidapet
    ]),
    route('F-33-14', '33', 'Primary feeder', 'GM-BS-04', 'GM-DX-12', 'Mylapore – Adyar 33 kV', [
      C.mylapore, [80.2680, 13.0230], [80.2630, 13.0130], C.adyar
    ]),

    // 11 kV secondary feeders · priority anchors & DER/BESS sites
    route('F-11-01', '11', 'Secondary feeder', 'GM-DX-06', 'GM-LM-01', 'Egmore – Rajiv Gandhi GH 11 kV', [
      C.egmore, [80.2700, 13.0835], C.rggh
    ]),
    route('F-11-02', '11', 'Secondary feeder', 'GM-DX-05', 'GM-LM-02', 'Kilpauk – Apollo Greams Road 11 kV', [
      C.kilpauk, [80.2455, 13.0710], C.apollo
    ]),
    route('F-11-03', '11', 'Secondary feeder', 'GM-DX-10', 'GM-LM-03', 'Porur – MIOT International 11 kV', [
      C.porur, [80.1545, 13.0290], C.miot
    ]),
    route('F-11-04', '11', 'Secondary feeder', 'GM-DX-07', 'GM-LM-04', 'Royapuram – Stanley Medical 11 kV', [
      C.royapuram, [80.2925, 13.1065], C.stanley
    ]),
    route('F-11-05', '11', 'Secondary feeder', 'GM-DX-02', 'GM-LM-05', 'Ambattur Industrial – Industrial Estate 11 kV', [
      C.ambatturInd, [80.1485, 13.0865], C.ambatturEstate
    ]),
    route('F-11-06', '11', 'Secondary feeder', 'GM-DX-03', 'GM-LM-06', 'Anna Nagar East – ICF Perambur 11 kV', [
      C.annaNagarEast, [80.2290, 13.0940], C.icf
    ]),
    route('F-11-07', '11', 'Secondary feeder', 'GM-DX-14', 'GM-LM-07', 'Saidapet – Guindy Industrial Estate 11 kV', [
      C.saidapet, [80.2160, 13.0190], [80.2060, 13.0130], C.guindyEstate
    ]),
    route('F-11-08', '11', 'Secondary feeder', 'GM-DX-13', 'GM-LM-08', 'Velachery – Tidel Park OMR 11 kV', [
      C.velachery, [80.2325, 12.9825], C.tidel
    ]),
    route('F-11-09', '11', 'Secondary feeder', 'GM-DX-10', 'GM-LM-09', 'Porur – DLF Cybercity 11 kV', [
      C.porur, [80.1605, 13.0200], [80.1690, 13.0135], C.dlf
    ]),
    route('F-11-10', '11', 'Secondary feeder', 'GM-DX-11', 'GM-LM-10', 'Chennai Airport yard – MAA Terminal 11 kV', [
      C.airportYard, [80.1735, 12.9870], C.maa
    ]),
    route('F-11-11', '11', 'Secondary feeder', 'GM-DX-11', 'GM-DER-01', 'Chennai Airport yard – Airport Solar Farm 11 kV', [
      C.airportYard, [80.1770, 12.9675], C.solar
    ]),
    route('F-11-12', '11', 'Secondary feeder', 'GM-DX-13', 'GM-DER-02', 'Velachery – OMR Rooftop PV Hub 11 kV', [
      C.velachery, [80.2260, 12.9550], [80.2360, 12.9370], C.omrSolar
    ]),
    route('F-11-13', '11', 'Secondary feeder', 'GM-DX-07', 'GM-DER-03', 'Royapuram – Ennore Coastal Wind Array 11 kV', [
      C.royapuram, [80.2980, 13.1360], [80.3020, 13.1600], [80.3100, 13.1840],
      [80.3170, 13.2030], C.wind
    ]),
    route('F-11-14', '11', 'Secondary feeder', 'GM-DX-02', 'GM-BES-01', 'Ambattur Industrial – Ambattur BESS 11 kV', [
      C.ambatturInd, [80.1365, 13.0975], C.bessAmbattur
    ]),
    route('F-11-15', '11', 'Secondary feeder', 'GM-DX-14', 'GM-BES-02', 'Saidapet – Guindy BESS 11 kV', [
      C.saidapet, [80.2145, 13.0190], [80.2040, 13.0080], C.bessGuindy
    ]),
    route('F-11-16', '11', 'Secondary feeder', 'GM-DX-03', 'GM-BES-03', 'Anna Nagar East – Anna Nagar BESS 11 kV', [
      C.annaNagarEast, [80.2130, 13.0895], C.bessAnnaNagar
    ])
  ];

  const lines = {
    type: 'FeatureCollection',
    features: routes
  };

  // ───────────────────────────────────────────────────────────────────────────
  // Normally-open FLISR backup ties
  // ───────────────────────────────────────────────────────────────────────────
  const assetDefById = new Map(ALL_ASSET_DEFS.map((def) => [def.id, def]));

  const TIE_DEFS = [
    {
      code: 'TIE-ANNA/KIL',
      fromId: 'GM-DX-03',
      toId: 'GM-DX-05',
      name: 'Anna Nagar East ↔ Kilpauk backup tie',
      capacity: 'Backup transfer · 8 MVA',
      points: [C.annaNagarEast, [80.2285, 13.0860], [80.2340, 13.0815], C.kilpauk]
    },
    {
      code: 'TIE-KOY/POR',
      fromId: 'GM-BS-03',
      toId: 'GM-DX-10',
      name: 'Koyambedu ↔ Porur backup tie',
      capacity: 'Backup transfer · 12 MVA',
      points: [C.koyambedu, [80.1870, 13.0510], [80.1720, 13.0375], [80.1625, 13.0335], C.porur]
    },
    {
      code: 'TIE-TNG/EGM',
      fromId: 'GM-DX-08',
      toId: 'GM-DX-06',
      name: 'T. Nagar ↔ Egmore backup tie',
      capacity: 'Backup transfer · 10 MVA',
      points: [C.tNagar, [80.2410, 13.0490], [80.2540, 13.0510], [80.2640, 13.0600], [80.2640, 13.0700], C.egmore]
    },
    {
      code: 'TIE-ADY/OMR',
      fromId: 'GM-DX-12',
      toId: 'GM-DER-02',
      name: 'Adyar ↔ OMR solar corridor backup tie',
      capacity: 'Backup transfer · 8 MVA',
      points: [C.adyar, [80.2620, 12.9940], [80.2570, 12.9750], [80.2540, 12.9520], C.omrSolar]
    },
    {
      code: 'TIE-POR/MAA',
      fromId: 'GM-DX-10',
      toId: 'GM-DX-11',
      name: 'Porur ↔ Chennai Airport backup tie',
      capacity: 'Backup transfer · 10 MVA',
      points: [C.porur, [80.1630, 13.0230], [80.1660, 13.0080], [80.1700, 12.9910], C.airportYard]
    },
    {
      code: 'TIE-ANW/AVD',
      fromId: 'GM-DX-04',
      toId: 'GM-DX-01',
      name: 'Anna Nagar West ↔ Avadi backup tie',
      capacity: 'Backup transfer · 8 MVA',
      points: [
        C.annaNagarWest, [80.1870, 13.1110], [80.1710, 13.1260], [80.1480, 13.1320],
        [80.1250, 13.1300], [80.1100, 13.1220], C.avadi
      ]
    }
  ];

  function buildTies() {
    const features = [];
    TIE_DEFS.forEach((tie, index) => {
      const fromDef = assetDefById.get(tie.fromId);
      const toDef = assetDefById.get(tie.toId);
      const badge = midpointAlong(tie.points);

      features.push({
        type: 'Feature',
        id: `${tie.code}-line`,
        properties: {
          id: tie.code,
          assetId: tie.code,
          code: tie.code,
          voltage: '11',
          kind: 'tie',
          from: tie.fromId,
          to: tie.toId,
          name: tie.name
        },
        geometry: { type: 'LineString', coordinates: tie.points }
      });

      features.push({
        type: 'Feature',
        id: tie.code,
        properties: {
          id: tie.code,
          assetId: tie.code,
          code: tie.code,
          name: tie.name,
          label: tie.code,
          category: 'tie_switch',
          kindLabel: 'Normally-Open Tie Switch',
          group: 'ties',
          voltage: '11 kV',
          capacity: tie.capacity,
          sensorStatus: UNMETERED,
          status: 'Normally open',
          role: `${fromDef ? fromDef.name : tie.fromId} ↔ ${toDef ? toDef.name : tie.toId}`,
          lng: badge[0],
          lat: badge[1],
          rank: 60 + index
        },
        geometry: { type: 'Point', coordinates: badge }
      });
    });
    return {
      type: 'FeatureCollection',
      features
    };
  }

  const ties = buildTies();

  const tieAssets = {
    type: 'FeatureCollection',
    features: ties.features.filter((feature) => feature.geometry.type === 'Point')
  };

  // ───────────────────────────────────────────────────────────────────────────
  // Public data contract
  // ───────────────────────────────────────────────────────────────────────────
  window.GRIDMIND_CHENNAI_DATA = {
    meta: {
      name: 'Greater Chennai Power Grid Atlas',
      version: '6.2',
      step: '01.5',
      datum: 'WGS 84',
      source: 'Static cartographic inventory · MapLibre GL JS + OpenFreeMap',
      sensorLabels: {
        metered: METERED,
        unmetered: UNMETERED
      },
      boundary: {
        source: 'OpenStreetMap Nominatim relation 1766358 — Chennai, Tamil Nadu, India',
        osmRelation: 1766358,
        rawRingCoordinates: 550,
        ringCoordinates: 255,
        uniqueVertices: 254,
        simplificationToleranceDeg: 0.0004,
        corridorUnions: [
          'Ennore / NCTPS coastal pocket',
          'Avadi – Ambattur Industrial western corridor',
          'MAA Airport – Airport Solar south-west corridor'
        ],
        interiorEnclaveFilled: true
      }
    },
    maskBoundary: CHENNAI_BOUNDARY,
    isolation,
    assets,
    tieAssets,
    footprints,
    lines,
    ties,
    counts: {
      powerPlants: PLANT_DEFS.length,
      bulkSubstations: BULK_DEFS.length,
      distributionYards: DIST_DEFS.length,
      derSites: DER_DEFS.length,
      landmarks: LANDMARK_DEFS.length,
      tieSwitches: TIE_DEFS.length,
      routes: routes.length,
      lines230: routes.filter((r) => r.properties.voltage === '230').length,
      lines110: routes.filter((r) => r.properties.voltage === '110').length,
      lines33: routes.filter((r) => r.properties.voltage === '33').length,
      lines11: routes.filter((r) => r.properties.voltage === '11').length,
      footprintParts: footprints.features.length
    }
  };
})();
