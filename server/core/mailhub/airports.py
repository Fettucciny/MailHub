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
