"""Time zones of airports by IATA code: itineraries give each time in the local time of its own airport.

The busier airports, by hand; one that isn't here falls back to what the caller has.
"""
from __future__ import annotations

from zoneinfo import ZoneInfo

_BY_ZONE = {
    "America/New_York": "ATL BOS JFK LGA EWR PHL DCA IAD BWI CLT RDU MCO MIA FLL TPA JAX PBI RSW SRQ PIT CLE CMH CVG DAY DTW GRR "
                        "BUF ROC SYR ALB BTV PWM BDL PVD MHT RIC ORF GSO GSP CHS SAV CAE AVL TYS LEX SWF ISP HPN ITH ELM BGM "
                        "ABE MDT AVP SCE CHO ROA LYH ILM FAY MYR EYW DAB MLB GNV TLH AGS TRI CRW FNT LAN TOL CAK ERI PIE SFB",
    "America/Detroit": "TVC MBS AZO PLN",
    "America/Indiana/Indianapolis": "IND FWA SBN",
    "America/Kentucky/Louisville": "SDF",
    "America/Chicago": "ORD MDW CMI BMI PIA SPI MLI RFD DEC UIN MWA STL MKE MSN GRB ATW MSP RST DLH DSM CID OMA LNK MCI ICT "
                       "TUL OKC DFW DAL IAH HOU AUS SAT CRP MFE HRL BRO LRD MAF LBB AMA ACT CLL TYR SHV BTR MSY LFT JAN GPT MEM "
                       "BNA CHA HSV BHM MOB MGM PNS VPS ECP LIT XNA FSM SGF COU EVV FSD FAR GFK BIS MOT JLN DBQ ALO SUX LSE CWA EAU",
    "America/Denver": "DEN COS GJT ASE EGE HDN DRO MTJ ABQ SAF SLC BIL BZN MSO GTF HLN FCA JAC CPR ELP RAP",
    "America/Boise": "BOI IDA SUN TWF",
    "America/Phoenix": "PHX AZA TUS FLG YUM",
    "America/Los_Angeles": "LAX SFO OAK SJC SAN SNA BUR ONT LGB PSP SBA SMF FAT MRY SBP RNO LAS PDX EUG MFR RDM SEA PAE GEG PSC BLI",
    "America/Anchorage": "ANC FAI JNU KTN SIT", "Pacific/Honolulu": "HNL OGG KOA LIH ITO",
    "America/Puerto_Rico": "SJU BQN PSE", "America/St_Thomas": "STT STX", "Pacific/Guam": "GUM",
    "America/Toronto": "YYZ YTZ YOW YUL YQB YHM YXU YKF", "America/Halifax": "YHZ", "America/St_Johns": "YYT",
    "America/Winnipeg": "YWG", "America/Regina": "YQR YXE", "America/Edmonton": "YYC YEG", "America/Vancouver": "YVR YYJ YLW",
    "America/Mexico_City": "MEX NLU GDL MTY BJX QRO OAX", "America/Cancun": "CUN CZM TQO", "America/Merida": "MID",
    "America/Bahia_Banderas": "PVR", "America/Mazatlan": "SJD MZT", "America/Tijuana": "TIJ",
    "America/Panama": "PTY", "America/Costa_Rica": "SJO LIR", "America/Guatemala": "GUA", "America/El_Salvador": "SAL",
    "America/Belize": "BZE", "America/Jamaica": "KIN MBJ", "America/Nassau": "NAS", "America/Havana": "HAV",
    "America/Santo_Domingo": "SDQ PUJ STI", "America/Aruba": "AUA", "America/Bogota": "BOG MDE CTG CLO", "America/Lima": "LIM CUZ",
    "America/Guayaquil": "UIO GYE", "America/Santiago": "SCL", "America/Argentina/Buenos_Aires": "EZE AEP",
    "America/Sao_Paulo": "GRU CGH VCP GIG SDU BSB CNF CWB POA FLN", "America/Montevideo": "MVD",
    "Atlantic/Reykjavik": "KEF", "Europe/London": "LHR LGW STN LTN LCY MAN EDI GLA BHX BRS NCL BFS", "Europe/Dublin": "DUB SNN ORK",
    "Europe/Lisbon": "LIS OPO FAO", "Europe/Madrid": "MAD BCN AGP PMI VLC SVQ BIO ALC IBZ", "Europe/Paris": "CDG ORY NCE LYS MRS TLS BOD NTE",
    "Europe/Brussels": "BRU CRL", "Europe/Amsterdam": "AMS EIN RTM", "Europe/Luxembourg": "LUX",
    "Europe/Berlin": "FRA MUC BER DUS HAM CGN STR HAJ NUE LEJ DRS", "Europe/Zurich": "ZRH GVA BSL", "Europe/Vienna": "VIE SZG INN",
    "Europe/Rome": "FCO CIA MXP LIN BGY VCE BLQ NAP PSA FLR CTA PMO", "Europe/Malta": "MLA", "Europe/Copenhagen": "CPH BLL",
    "Europe/Stockholm": "ARN GOT", "Europe/Oslo": "OSL BGO TRD SVG TOS", "Europe/Helsinki": "HEL RVN", "Europe/Tallinn": "TLL",
    "Europe/Riga": "RIX", "Europe/Vilnius": "VNO", "Europe/Warsaw": "WAW KRK GDN WRO", "Europe/Prague": "PRG",
    "Europe/Budapest": "BUD", "Europe/Bucharest": "OTP CLJ", "Europe/Sofia": "SOF", "Europe/Belgrade": "BEG",
    "Europe/Zagreb": "ZAG SPU DBV", "Europe/Athens": "ATH SKG HER JTR JMK", "Europe/Istanbul": "IST SAW AYT ESB ADB",
    "Europe/Moscow": "SVO DME VKO LED",
    "Asia/Jerusalem": "TLV", "Asia/Amman": "AMM", "Asia/Beirut": "BEY", "Africa/Cairo": "CAI", "Asia/Riyadh": "RUH JED DMM",
    "Asia/Qatar": "DOH", "Asia/Dubai": "DXB AUH SHJ DWC", "Asia/Kuwait": "KWI", "Asia/Bahrain": "BAH", "Asia/Muscat": "MCT",
    "Africa/Casablanca": "CMN RAK", "Africa/Tunis": "TUN", "Africa/Lagos": "LOS ABV", "Africa/Accra": "ACC",
    "Africa/Addis_Ababa": "ADD", "Africa/Nairobi": "NBO", "Africa/Johannesburg": "JNB CPT DUR", "Indian/Mauritius": "MRU",
    "Asia/Tashkent": "TAS", "Asia/Almaty": "ALA NQZ", "Asia/Karachi": "KHI LHE ISB",
    "Asia/Kolkata": "DEL BOM BLR MAA HYD CCU COK AMD GOI PNQ", "Asia/Colombo": "CMB", "Asia/Kathmandu": "KTM", "Asia/Dhaka": "DAC",
    "Indian/Maldives": "MLE", "Asia/Yangon": "RGN", "Asia/Bangkok": "BKK DMK HKT CNX USM KBV", "Asia/Phnom_Penh": "PNH SAI",
    "Asia/Vientiane": "VTE LPQ", "Asia/Ho_Chi_Minh": "SGN HAN DAD CXR PQC", "Asia/Kuala_Lumpur": "KUL PEN LGK BKI KCH",
    "Asia/Singapore": "SIN", "Asia/Jakarta": "CGK SUB JOG", "Asia/Makassar": "DPS", "Asia/Manila": "MNL CEB CRK",
    "Asia/Hong_Kong": "HKG", "Asia/Macau": "MFM", "Asia/Taipei": "TPE TSA KHH RMQ",
    "Asia/Shanghai": "PEK PKX PVG SHA CAN SZX CTU TFU CKG XIY WUH CSX HGH NKG TAO TSN DLC SHE HRB CGQ XMN FOC KMG KWE NNG KWL "
                     "HAK SYX CGO TNA HFE KHN TYN SJW HET INC LHW XNN LXA NGB WNZ WUX CZX ZUH JJN YNT LJG JHG",
    "Asia/Ulaanbaatar": "UBN", "Asia/Seoul": "ICN GMP PUS CJU TAE",
    "Asia/Tokyo": "NRT HND KIX ITM UKB NGO CTS FUK OKA SDJ HIJ KOJ KMJ KMQ",
    "Australia/Sydney": "SYD CBR", "Australia/Melbourne": "MEL AVV", "Australia/Brisbane": "BNE OOL CNS", "Australia/Adelaide": "ADL",
    "Australia/Perth": "PER", "Australia/Darwin": "DRW", "Australia/Hobart": "HBA", "Pacific/Auckland": "AKL CHC WLG ZQN",
    "Pacific/Fiji": "NAN", "Pacific/Tahiti": "PPT",
}
_BY_ZONE["Asia/Shanghai"] += " URC"      # tickets use Beijing time in Xinjiang too
_ZONE = {code: zone for zone, codes in _BY_ZONE.items() for code in codes.split()}


def airport_tz(code: str | None) -> ZoneInfo | None:
    zone = _ZONE.get((code or "").strip().upper())
    return ZoneInfo(zone) if zone else None


# City names, for itineraries; an airport that isn't here shows its code.
_CITIES = """
ATL Atlanta|BOS Boston|JFK New York|LGA New York|EWR Newark|PHL Philadelphia|DCA Washington|IAD Washington|BWI Baltimore|
CLT Charlotte|RDU Raleigh|MCO Orlando|MIA Miami|FLL Fort Lauderdale|TPA Tampa|JAX Jacksonville|RSW Fort Myers|PIT Pittsburgh|
CLE Cleveland|CMH Columbus|CVG Cincinnati|DTW Detroit|GRR Grand Rapids|BUF Buffalo|ROC Rochester|SYR Syracuse|ALB Albany|
PVD Providence|RIC Richmond|ORF Norfolk|CHS Charleston|SAV Savannah|ITH Ithaca|IND Indianapolis|SBN South Bend|SDF Louisville|
ORD Chicago|MDW Chicago|CMI Champaign|BMI Bloomington|PIA Peoria|SPI Springfield|MLI Moline|MSP Minneapolis|STL St. Louis|
MKE Milwaukee|MSN Madison|DSM Des Moines|CID Cedar Rapids|OMA Omaha|MCI Kansas City|TUL Tulsa|OKC Oklahoma City|DFW Dallas|
DAL Dallas|IAH Houston|HOU Houston|AUS Austin|SAT San Antonio|CLL College Station|MSY New Orleans|MEM Memphis|BNA Nashville|
HSV Huntsville|BHM Birmingham|TYS Knoxville|DEN Denver|COS Colorado Springs|ASE Aspen|ABQ Albuquerque|SAF Santa Fe|
SLC Salt Lake City|BZN Bozeman|JAC Jackson Hole|BOI Boise|PHX Phoenix|TUS Tucson|FLG Flagstaff|LAX Los Angeles|SFO San Francisco|
OAK Oakland|SJC San Jose|SAN San Diego|SNA Santa Ana|BUR Burbank|SBA Santa Barbara|SMF Sacramento|RNO Reno|LAS Las Vegas|
PDX Portland|SEA Seattle|GEG Spokane|ANC Anchorage|FAI Fairbanks|HNL Honolulu|OGG Maui|KOA Kona|LIH Kauai|SJU San Juan|GUM Guam|
YYZ Toronto|YOW Ottawa|YUL Montreal|YQB Quebec City|YHZ Halifax|YWG Winnipeg|YYC Calgary|YEG Edmonton|YVR Vancouver|
MEX Mexico City|GDL Guadalajara|MTY Monterrey|CUN Cancun|PVR Puerto Vallarta|SJD Los Cabos|PTY Panama City|SJO San Jose, Costa Rica|
LIR Liberia, Costa Rica|MBJ Montego Bay|NAS Nassau|HAV Havana|PUJ Punta Cana|BOG Bogota|LIM Lima|CUZ Cusco|SCL Santiago|
EZE Buenos Aires|GRU Sao Paulo|GIG Rio de Janeiro|KEF Reykjavik|LHR London|LGW London|STN London|LTN London|LCY London|
MAN Manchester|EDI Edinburgh|GLA Glasgow|DUB Dublin|LIS Lisbon|OPO Porto|MAD Madrid|BCN Barcelona|AGP Malaga|SVQ Seville|
CDG Paris|ORY Paris|NCE Nice|LYS Lyon|MRS Marseille|TLS Toulouse|BRU Brussels|AMS Amsterdam|LUX Luxembourg|FRA Frankfurt|
MUC Munich|BER Berlin|DUS Dusseldorf|HAM Hamburg|CGN Cologne|STR Stuttgart|ZRH Zurich|GVA Geneva|BSL Basel|VIE Vienna|
FCO Rome|MXP Milan|LIN Milan|VCE Venice|BLQ Bologna|NAP Naples|FLR Florence|CPH Copenhagen|ARN Stockholm|GOT Gothenburg|OSL Oslo|
BGO Bergen|HEL Helsinki|TLL Tallinn|RIX Riga|VNO Vilnius|WAW Warsaw|KRK Krakow|PRG Prague|BUD Budapest|OTP Bucharest|SOF Sofia|
BEG Belgrade|ZAG Zagreb|SPU Split|DBV Dubrovnik|ATH Athens|JTR Santorini|IST Istanbul|SAW Istanbul|SVO Moscow|LED St. Petersburg|
TLV Tel Aviv|AMM Amman|CAI Cairo|RUH Riyadh|JED Jeddah|DOH Doha|DXB Dubai|AUH Abu Dhabi|KWI Kuwait City|MCT Muscat|
CMN Casablanca|RAK Marrakesh|LOS Lagos|ACC Accra|ADD Addis Ababa|NBO Nairobi|JNB Johannesburg|CPT Cape Town|
DEL Delhi|BOM Mumbai|BLR Bengaluru|MAA Chennai|HYD Hyderabad|CCU Kolkata|CMB Colombo|KTM Kathmandu|DAC Dhaka|MLE Male|
RGN Yangon|BKK Bangkok|DMK Bangkok|HKT Phuket|CNX Chiang Mai|PNH Phnom Penh|SGN Ho Chi Minh City|HAN Hanoi|DAD Da Nang|
KUL Kuala Lumpur|PEN Penang|SIN Singapore|CGK Jakarta|DPS Bali|MNL Manila|CEB Cebu|HKG Hong Kong|MFM Macau|TPE Taipei|TSA Taipei|
KHH Kaohsiung|PEK Beijing|PKX Beijing|PVG Shanghai|SHA Shanghai|CAN Guangzhou|SZX Shenzhen|CTU Chengdu|TFU Chengdu|CKG Chongqing|
XIY Xi'an|WUH Wuhan|CSX Changsha|HGH Hangzhou|NKG Nanjing|TAO Qingdao|TSN Tianjin|DLC Dalian|SHE Shenyang|HRB Harbin|
CGQ Changchun|XMN Xiamen|FOC Fuzhou|KMG Kunming|KWE Guiyang|NNG Nanning|KWL Guilin|HAK Haikou|SYX Sanya|CGO Zhengzhou|TNA Jinan|
HFE Hefei|KHN Nanchang|TYN Taiyuan|SJW Shijiazhuang|HET Hohhot|INC Yinchuan|LHW Lanzhou|XNN Xining|LXA Lhasa|URC Urumqi|NGB Ningbo|
WNZ Wenzhou|WUX Wuxi|LJG Lijiang|ICN Seoul|GMP Seoul|PUS Busan|CJU Jeju|NRT Tokyo|HND Tokyo|KIX Osaka|ITM Osaka|NGO Nagoya|
CTS Sapporo|FUK Fukuoka|OKA Okinawa|SDJ Sendai|HIJ Hiroshima|SYD Sydney|CBR Canberra|MEL Melbourne|BNE Brisbane|CNS Cairns|
ADL Adelaide|PER Perth|AKL Auckland|CHC Christchurch|WLG Wellington|ZQN Queenstown|NAN Fiji|PPT Tahiti
"""
_CITY = dict(x.strip().split(" ", 1) for x in _CITIES.replace("\n", "").split("|") if x.strip())


def city(code: str | None) -> str:
    return _CITY.get((code or "").strip().upper(), "")
