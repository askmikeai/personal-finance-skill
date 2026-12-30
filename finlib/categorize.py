"""Turn raw bank descriptions into a merchant, a category and a kind.

kind: spend (counts as spending; a positive amount is a refund), income,
transfer (card payments and moves between your own accounts), investing.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

# category -> group. Bills come first.
CATEGORY_GROUPS: dict[str, str] = {
    "Rent": "Bills", "Insurance": "Bills", "Internet": "Bills", "Electricity": "Bills",
    "Phone": "Bills", "Claude": "Bills", "Utilities": "Bills",
    "Loans & Buy Now Pay Later": "Bills",
    "Streaming & Media": "Subscriptions", "AI Tools": "Subscriptions",
    "Apps & Software": "Subscriptions", "Memberships": "Subscriptions",
    "Groceries": "Everyday", "Dining": "Everyday", "Gas & Auto": "Everyday",
    "Rideshare & Transit": "Everyday", "Shopping": "Everyday", "Health": "Everyday",
    "Travel": "Everyday", "Entertainment": "Everyday", "Betting": "Everyday",
    "Personal Care": "Everyday", "Home": "Everyday", "Cash & ATM": "Everyday",
    "Taxes & Government": "Everyday", "Other": "Everyday",
    "Fees & Interest": "Fees",
    "Card Payment": "Not spending", "Transfer": "Not spending", "Investing": "Not spending",
    "Income": "Not spending",
}
BILL_CATEGORIES = ["Rent", "Insurance", "Internet", "Electricity", "Phone", "Claude"]
SUBSCRIPTION_CATEGORIES = [c for c, g in CATEGORY_GROUPS.items() if g == "Subscriptions"]


def kind_for(category: str) -> str:
    return {"Card Payment": "transfer", "Transfer": "transfer",
            "Investing": "investing", "Income": "income"}.get(category, "spend")


# (pattern, merchant name, category). First match wins, so specific patterns come first.
_RULES: list[tuple[str, str, str]] = [
    # fees and interest
    (r"INTEREST CHARGE|INTEREST CHARGED|PURCHASE INTEREST|INTEREST ON (PURCHASES|CASH)|FINANCE CHARGE", "Interest charged", "Fees & Interest"),
    (r"LATE (PAYMENT )?FEE|LATE CHARGE", "Late fee", "Fees & Interest"),
    (r"ANNUAL (MEMBERSHIP )?FEE|ANNUAL CARD FEE", "Card annual fee", "Fees & Interest"),
    (r"FOREIGN TRANS(ACTION)? FEE|INTL TRANSACTION FEE|INTERNATIONAL TRANSACTION FEE", "Foreign transaction fee", "Fees & Interest"),
    (r"OVERDRAFT|NSF FEE|NON-SUFFICIENT|INSUFFICIENT FUNDS|RETURNED ITEM FEE", "Overdraft fee", "Fees & Interest"),
    (r"MONTHLY SERVICE FEE|MAINTENANCE FEE|ACCOUNT FEE|SERVICE CHARGE", "Bank account fee", "Fees & Interest"),
    (r"ATM (FEE|SURCHARGE)|NON-WF ATM|NON-NETWORK ATM", "ATM fee", "Fees & Interest"),
    (r"CASH ADVANCE FEE|BALANCE TRANSFER FEE|WIRE (TRANSFER )?FEE", "Card fee", "Fees & Interest"),
    # bills
    (r"ANTHROPIC|CLAUDE\.AI|CLAUDE AI", "Claude", "Claude"),
    (r"XFINITY MOBILE", "Xfinity Mobile", "Phone"),
    (r"SPECTRUM MOBILE", "Spectrum Mobile", "Phone"),
    (r"VERIZON ?WIRELESS|VZWRLSS|VZ WIRELESS", "Verizon Wireless", "Phone"),
    (r"VERIZON\W*FIOS|\bFIOS\b", "Verizon Fios", "Internet"),
    (r"AT&T\W*U-?VERSE|ATT\W*U-?VERSE|AT&T INTERNET|ATT INTERNET", "AT&T Internet", "Internet"),
    (r"\bAT&T\b|\bATT\*|\bATT BILL|ATT PAYMENT|AT&T WIRELESS", "AT&T", "Phone"),
    (r"T-MOBILE|TMOBILE|T MOBILE", "T-Mobile", "Phone"),
    (r"MINT MOBILE", "Mint Mobile", "Phone"),
    (r"VISIBLE\b", "Visible", "Phone"),
    (r"CRICKET WIRELESS|CRICKET\b", "Cricket", "Phone"),
    (r"GOOGLE\W*FI\b|GOOGLE\W*FI\W", "Google Fi", "Phone"),
    (r"US MOBILE|BOOST MOBILE|METRO ?BY ?T|METROPCS|TELLO|\bTING\b|CONSUMER CELLULAR", "Mobile carrier", "Phone"),
    (r"VERIZON", "Verizon", "Phone"),
    (r"COMCAST|XFINITY", "Xfinity", "Internet"),
    (r"SPECTRUM|CHARTER COMM", "Spectrum", "Internet"),
    (r"COX COMM|COX CABLE", "Cox", "Internet"),
    (r"OPTIMUM|ALTICE", "Optimum", "Internet"),
    (r"FRONTIER COMM|FRONTIER INTERNET", "Frontier", "Internet"),
    (r"CENTURYLINK|CENTURY LINK|QUANTUM FIBER", "CenturyLink", "Internet"),
    (r"STARLINK", "Starlink", "Internet"),
    (r"GOOGLE\W*FIBER", "Google Fiber", "Internet"),
    (r"\bRCN\b|ASTOUND|WOW INTERNET|EARTHLINK|WINDSTREAM|KINETIC", "Internet provider", "Internet"),
    (r"DUKE ?-?ENERGY|DUKEENERGY", "Duke Energy", "Electricity"),
    (r"\bPECO\b", "PECO", "Electricity"),
    (r"PSE&G|\bPSEG\b", "PSE&G", "Electricity"),
    (r"CON ?ED\b|CONEDISON|CONSOLIDATED EDISON", "Con Edison", "Electricity"),
    (r"DOMINION ENERGY|XCEL ENERGY|PG&E|PACIFIC GAS|SOUTHERN CALIFORNIA EDISON|\bSCE\b|EVERSOURCE|NATIONAL GRID|AMEREN|ENTERGY|GEORGIA POWER|\bTECO\b|TAMPA ELECTRIC|\bCOMED\b|COMMONWEALTH EDISON|DTE ENERGY|CONSUMERS ENERGY|JCP&L|JERSEY CENTRAL|\bPPL\b|\bBGE\b|BALTIMORE GAS|PEPCO|APPALACHIAN POWER|\bAEP\b|TXU ENERGY|RELIANT ENERGY|\bSRP\b|SALT RIVER|ARIZONA PUBLIC|ALABAMA POWER|\bOG&E\b|EVERGY|FIRST ?ENERGY|ROCKY MOUNTAIN POWER|PACIFICORP|\bLADWP\b|SDG&E", "Power company", "Electricity"),
    (r"ELECTRIC\b|ELECTRICITY|POWER CO\b|POWER & LIGHT|LIGHT & POWER", "Electric company", "Electricity"),
    (r"WATER (DEPT|UTIL|DISTRICT|AUTHORITY|SERVICE|BILL)|SEWER|WASTE MANAGEMENT|REPUBLIC SERVICES|NATURAL GAS|PIEDMONT NATURAL|ATMOS ENERGY|\bNICOR\b|SOCALGAS|PEOPLES GAS|WASHINGTON GAS|COLUMBIA GAS|CENTERPOINT|\bSPIRE\b", "Utility", "Utilities"),
    (r"GEICO", "GEICO", "Insurance"),
    (r"PROGRESSIVE", "Progressive", "Insurance"),
    (r"STATE FARM", "State Farm", "Insurance"),
    (r"ALLSTATE", "Allstate", "Insurance"),
    (r"LIBERTY MUTUAL", "Liberty Mutual", "Insurance"),
    (r"LEMONADE", "Lemonade", "Insurance"),
    (r"NATIONWIDE|FARMERS INS|\bUSAA\b|ROOT INS|TRAVELERS|HARTFORD|ERIE INS|\bAMICA\b|METLIFE|PRUDENTIAL|AFLAC|OSCAR HEALTH|BLUE ?CROSS|\bBCBS\b|ANTHEM|AETNA|CIGNA|UNITEDHEALTH|\bUHC\b|KAISER|HUMANA|HIPPO INS|ASSURANT|ASPCA PET|TRUPANION|HEALTHY PAWS", "Insurer", "Insurance"),
    (r"\bINSURANCE\b|\bINS PREM|\bINS PMT|INSURANCE PREM", "Insurance", "Insurance"),
    (r"BILT\W*RENT|\bRENT\b|RENTPAYMENT|APPFOLIO|RENTCAFE|YARDI|RESIDENT PORTAL|CLICKPAY|PAYLEASE|\bZEGO\b|COZY\.CO|BUILDIUM|ENTRATA|RENTEC|ZILLOW RENT|PROPERTY MGMT|PROPERTY MANAGEMENT|\bAPARTMENTS?\b|\bAPTS\b", "Rent", "Rent"),
    (r"AFFIRM|KLARNA|AFTERPAY|SEZZLE|\bZIP\.CO\b|QUADPAY|PAYPAL PAY ?IN ?4", "Buy now, pay later", "Loans & Buy Now Pay Later"),
    (r"NAVIENT|NELNET|MOHELA|AIDVANTAGE|SALLIE MAE|GREAT LAKES ED|EDFINANCIAL|FEDLOAN|DEPT OF ED|DEPT EDUCATION", "Student loan", "Loans & Buy Now Pay Later"),
    (r"TOYOTA FIN|HONDA FIN|ALLY AUTO|ALLY BANK|CAPITAL ONE AUTO|SANTANDER CONSUMER|CARMAX AUTO|GM FINANCIAL|FORD CREDIT|TESLA FINANCE|AUTO LOAN|CAR LOAN", "Auto loan", "Loans & Buy Now Pay Later"),
    (r"SOFI (LOAN|PERSONAL)|UPSTART|LENDINGCLUB|PROSPER FUNDING|\bBEST EGG\b|LIGHTSTREAM|MARCUS LOAN|AVANT\b|ONEMAIN", "Personal loan", "Loans & Buy Now Pay Later"),
    # streaming, news and media
    (r"NETFLIX", "Netflix", "Streaming & Media"),
    (r"HULU", "Hulu", "Streaming & Media"),
    (r"DISNEY ?PLUS|DISNEYPLUS|DISNEY\+", "Disney+", "Streaming & Media"),
    (r"\bMAX\.COM\b|HBO ?MAX|HBOMAX|\bHBO\b", "Max", "Streaming & Media"),
    (r"PARAMOUNT ?\+|PARAMOUNT ?PLUS|PARAMOUNTPLUS", "Paramount+", "Streaming & Media"),
    (r"PEACOCK", "Peacock", "Streaming & Media"),
    (r"SPOTIFY", "Spotify", "Streaming & Media"),
    (r"YOUTUBE ?TV|YOUTUBETV", "YouTube TV", "Streaming & Media"),
    (r"YOUTUBE|GOOGLE\W*YOUTUBE", "YouTube Premium", "Streaming & Media"),
    (r"PRIME VIDEO|AMAZON CHANNELS|AMZN CHANNELS", "Prime Video channels", "Streaming & Media"),
    (r"AMAZON MUSIC|AMZN MUSIC", "Amazon Music", "Streaming & Media"),
    (r"AUDIBLE", "Audible", "Streaming & Media"),
    (r"KINDLE ?(UNLTD|UNLIMITED)", "Kindle Unlimited", "Streaming & Media"),
    (r"SIRIUS ?XM", "SiriusXM", "Streaming & Media"),
    (r"PANDORA|\bTIDAL\b|DEEZER|CRUNCHYROLL|FUBO|SLING\.COM|SLING TV|\bPHILO\b|ESPN ?\+|ESPN PLUS|\bDAZN\b|STARZ|SHOWTIME|AMC ?\+|AMC PLUS|BRITBOX|\bMUBI\b|CRITERION|DISCOVERY ?\+|DISCOVERYPLUS|APPLE TV|TWITCH", "Streaming service", "Streaming & Media"),
    (r"XBOX GAME ?PASS|XBOX LIVE|PLAYSTATION ?(PLUS|NETWORK)|NINTENDO ONLINE", "Gaming subscription", "Streaming & Media"),
    (r"NYTIMES|NEW YORK TIMES|\bNYT\b", "New York Times", "Streaming & Media"),
    (r"\bWSJ\b|WALL STREET JOURNAL|DOW JONES", "Wall Street Journal", "Streaming & Media"),
    (r"WASHPOST|WASHINGTON POST|MEDIUM\.COM|MEDIUM MEMBER|SUBSTACK|THE ATHLETIC|ECONOMIST|BLOOMBERG", "News subscription", "Streaming & Media"),
    # AI tools
    (r"OPENAI|CHATGPT", "ChatGPT (OpenAI)", "AI Tools"),
    (r"\bRUNWAY\b", "Runway", "AI Tools"),
    (r"PERPLEXITY", "Perplexity", "AI Tools"),
    (r"MIDJOURNEY", "Midjourney", "AI Tools"),
    (r"ELEVEN ?LABS", "ElevenLabs", "AI Tools"),
    (r"CURSOR|ANYSPHERE", "Cursor", "AI Tools"),
    (r"REPLIT", "Replit", "AI Tools"),
    (r"GEMINI|GOOGLE ONE AI", "Google Gemini", "AI Tools"),
    (r"COPILOT", "Microsoft Copilot", "AI Tools"),
    (r"\bX\.AI\b|\bXAI\b|\bGROK\b", "Grok", "AI Tools"),
    (r"RUNWAY ?ML|RUNWAYML|\bSUNO\b|\bUDIO\b|CHARACTER\.AI|\bPOE\b|HUGGING ?FACE|REPLICATE|TOGETHER\.AI|TOGETHER AI|\bGROQ\b|HEYGEN|SYNTHESIA|DESCRIPT|OTTER\.AI|FIREFLIES|JASPER|LOVABLE|STACKBLITZ|BOLT\.NEW|WINDSURF|CODEIUM|COGNITION|LEONARDO\.AI|KREA|PIKA|IDEOGRAM", "AI tool", "AI Tools"),
    # apps and software
    (r"APPLE\.?\s?COM/?\s?BILL|ITUNES\.COM|APPLE SERVICES", "Apple (App Store & iCloud)", "Apps & Software"),   # Cash App: "APPLE COM BILL"
    (r"CAPCUT", "CapCut", "Apps & Software"),
    (r"WETRANSFER", "WeTransfer", "Apps & Software"),
    (r"PADDLE\.NET\W*TIMING", "Timing", "Apps & Software"),
    (r"PADDLE\.NET", "Paddle", "Apps & Software"),          # sells many apps: the description names which
    (r"HOSTINGER", "Hostinger", "Apps & Software"),
    (r"HETZNER", "Hetzner", "Apps & Software"),
    (r"LUCID SOFTWARE", "Lucid", "Apps & Software"),
    (r"OURARING|OURA RING", "Oura membership", "Memberships"),
    (r"ENVATO", "Envato", "Apps & Software"),
    (r"GODADDY", "GoDaddy", "Apps & Software"),
    (r"DIGITALOCEA", "DigitalOcean", "Apps & Software"),
    (r"PRIVATEINTE|PRIVATE INTERNET", "Private Internet Access", "Apps & Software"),
    (r"GOOGLE\W*(GSUITE|WORKSPACE)", "Google Workspace", "Apps & Software"),
    (r"GOOGLE\W*(GOOGLE\W*)?(ONE\b|STORAGE|O\b)|GOOGLE\*G1", "Google One", "Apps & Software"),
    (r"GOOGLE\W*DOMAINS", "Google Domains", "Apps & Software"),
    (r"GOOGLE\W*PLAY", "Google Play", "Apps & Software"),
    (r"GOOGLE\W*CLOUD|\bGCP\b", "Google Cloud", "Apps & Software"),
    (r"MICROSOFT|\bMSFT\b|MICROSOFT 365|OFFICE 365", "Microsoft", "Apps & Software"),
    (r"ADOBE", "Adobe", "Apps & Software"),
    (r"DROPBOX", "Dropbox", "Apps & Software"),
    (r"GITHUB", "GitHub", "Apps & Software"),
    (r"VERCEL", "Vercel", "Apps & Software"),
    (r"AMAZON WEB SERVICES|\bAWS\b", "AWS", "Apps & Software"),
    (r"NOTION|CANVA|FIGMA|NETLIFY|DIGITALOCEAN|HEROKU|RENDER\.COM|FLY\.IO|RAILWAY|SUPABASE|NEON\.TECH|NEON TECH|CLOUDFLARE|TAILSCALE|GODADDY|NAMECHEAP|SQUARESPACE|\bSQSP\b|WIX\.COM|SHOPIFY|WEBFLOW|ZOOM\.US|ZOOM VIDEO|SLACK|LINKEDIN|1PASSWORD|LASTPASS|DASHLANE|BITWARDEN|NORD ?VPN|EXPRESSVPN|SURFSHARK|PROTON|NORTON|MCAFEE|MALWAREBYTES|GRAMMARLY|EVERNOTE|TODOIST|CALENDLY|DOCUSIGN|JETBRAINS|SETAPP|LINEAR\.APP|ATLASSIAN|\bASANA\b|MONDAY\.COM|AIRTABLE|ZAPIER|MAKE\.COM|TWILIO|SENDGRID|MAILCHIMP|CONVERTKIT|BEEHIIV|\bLOOM\b|ICLOUD", "Software subscription", "Apps & Software"),
    # memberships
    (r"PRIME MEMBERSHIP|AMAZON PRIME|AMZN PRIME|PRIME\*", "Amazon Prime", "Memberships"),
    (r"COSTCO.*(MEMBERSHIP|ANNUAL|RENEWAL)|SAMS ?CLUB.*(MEMBERSHIP|RENEWAL)|BJS.*MEMBERSHIP", "Warehouse club membership", "Memberships"),
    (r"WALMART ?\+|WALMART PLUS|WMT PLUS", "Walmart+", "Memberships"),
    (r"INSTACART ?\+|INSTACART PLUS|INSTACART MEMBERSHIP", "Instacart+", "Memberships"),
    (r"DASHPASS", "DashPass", "Memberships"),
    (r"UBER\W*ONE\b", "Uber One", "Memberships"),
    (r"GRUBHUB ?\+|GRUBHUB PLUS", "Grubhub+", "Memberships"),
    (r"PLANET FIT", "Planet Fitness", "Memberships"),
    (r"EQUINOX|LA FITNESS|ANYTIME FITNESS|CRUNCH FIT|24 HOUR FIT|ORANGETHEORY|ORANGE THEORY|CLASSPASS|PELOTON|\bF45\b|\bYMCA\b|GOLDS GYM|LIFE ?TIME FIT|SOULCYCLE|BARRYS|\bGYM\b|FITNESS", "Gym / fitness", "Memberships"),
    (r"\bNOOM\b|WEIGHTWATCHERS|WW INTL|HEADSPACE|CALM\.COM|CALM APP|DUOLINGO|MASTERCLASS|COURSERA|UDEMY|SKILLSHARE|BUMBLE|TINDER|HINGE|MATCH\.COM|\bAAA\b|HELLOFRESH|HELLO FRESH|FACTOR ?75|BLUE APRON|HOME CHEF|DOLLAR SHAVE|PATREON", "Membership", "Memberships"),
    # everyday spending
    (r"UBER\W*EATS|UBEREATS", "Uber Eats", "Dining"),
    (r"DOORDASH|\bDD \*", "DoorDash", "Dining"),
    (r"GRUBHUB|SEAMLESS|POSTMATES", "Food delivery", "Dining"),
    (r"STARBUCKS", "Starbucks", "Dining"),
    (r"DUNKIN|DUTCH BROS|TIM HORTONS|PEETS|BLUE BOTTLE|MCDONALD|CHIPOTLE|CHICK-FIL-A|CHICKFILA|SWEETGREEN|PANERA|TACO BELL|WENDY|BURGER KING|SUBWAY|DOMINO|PIZZA HUT|PAPA JOHN|SHAKE SHACK|FIVE GUYS|\bCAVA\b|WINGSTOP|POPEYES|\bKFC\b|JIMMY JOHN|PANDA EXPRESS|\bTST\*|RESTAURANT|\bGRILL\b|\bCAFE\b|PIZZA|SUSHI|TAQUERIA|BISTRO|KITCHEN|\bDINER\b|BAKERY|COFFEE|BRASSERIE|\bDELI\b|TAVERN|\bPUB\b", "Restaurant", "Dining"),
    (r"WHOLE ?FOODS|WHOLEFDS", "Whole Foods", "Groceries"),
    (r"TRADER JOE", "Trader Joe's", "Groceries"),
    (r"INSTACART", "Instacart", "Groceries"),
    (r"COSTCO GAS", "Costco Gas", "Gas & Auto"),
    (r"COSTCO", "Costco", "Groceries"),
    (r"KROGER|SAFEWAY|\bALDI\b|WEGMANS|\bHEB\b|H-E-B|MEIJER|SPROUTS|FOOD LION|GIANT EAGLE|GIANT FOOD|STOP & SHOP|STOP AND SHOP|SHOPRITE|HARRIS TEETER|ALBERTSONS|\bVONS\b|RALPHS|FRESH MARKET|WINN-?DIXIE|SAMS ?CLUB|BJS WHOLESALE|FOOD BAZAAR|KEY FOOD|FAIRWAY|GROCERY|SUPERMARKET|MARKET BASKET", "Grocery store", "Groceries"),
    (r"SHELL\b|EXXON|\bMOBIL\b|CHEVRON|\bBP\b|SUNOCO|CITGO|MARATHON PETRO|SPEEDWAY|\bWAWA\b|SHEETZ|QUIKTRIP|RACETRAC|CIRCLE K|7-ELEVEN|7 ELEVEN|VALERO|\bARCO\b|PHILLIPS 66|CONOCO|MURPHY USA|CASEYS|GULF OIL|\bGAS STATION\b", "Gas station", "Gas & Auto"),
    (r"JIFFY LUBE|VALVOLINE|AUTOZONE|ADVANCE AUTO|O'?REILLY AUTO|\bNAPA\b|PEP BOYS|FIRESTONE|DISCOUNT TIRE|SUPERCHARG|CHARGEPOINT|ELECTRIFY AMERICA|\bEVGO\b|CAR ?WASH|PARKING|PARK ?MOBILE|SPOTHERO|E-?ZPASS|SUNPASS|FASTRAK|\bTOLL", "Car / parking / tolls", "Gas & Auto"),
    (r"\bLYFT\b", "Lyft", "Rideshare & Transit"),
    (r"\bUBER\b|UBER\W*TRIP", "Uber", "Rideshare & Transit"),
    (r"\bMTA\b|NYCT|\bOMNY\b|METROCARD|\bBART\b|CLIPPER|SEPTA|WMATA|\bMBTA\b|\bCTA\b|VENTRA|AMTRAK|GREYHOUND|CITI ?BIKE|\bLIME\b|\bREVEL\b|\bNJT\b|NJ TRANSIT|\bLIRR\b|METRO-?NORTH", "Transit", "Rideshare & Transit"),
    (r"DRAFTKINGS|FANDUEL|BETMGM|CAESARS SPORT|PRIZEPICKS|UNDERDOG|BET365|POINTSBET|BETRIVERS|FANATICS BET|CHUMBA|STAKE\.US", "Sportsbook / betting", "Betting"),
    (r"AMAZON|AMZN", "Amazon", "Shopping"),
    (r"TARGET\b", "Target", "Shopping"),
    (r"WALMART|WAL-MART|WM SUPERCENTER", "Walmart", "Shopping"),
    (r"APPLE STORE|APPLE\.COM/US|APPLE ONLINE", "Apple Store", "Shopping"),
    (r"BEST ?BUY|EBAY|ETSY|SHEIN|\bTEMU\b|ALIEXPRESS|\bNIKE\b|ADIDAS|MACY|NORDSTROM|TJ ?MAXX|\bTJX\b|MARSHALLS|ROSS STORES|OLD NAVY|\bGAP\b|BANANA REPUBLIC|UNIQLO|\bZARA\b|\bH&M\b|DOLLAR TREE|DOLLAR GENERAL|FAMILY DOLLAR|STAPLES|OFFICE DEPOT|MICRO CENTER|B&H PHOTO|NEWEGG|GAMESTOP|BARNES ?& ?NOBLE|CHEWY|PETCO|PETSMART|KOHLS|\bJCPENNEY\b|SAKS|BLOOMINGDALE|URBAN OUTFITTERS|LULULEMON|ZAPPOS", "Store", "Shopping"),
    (r"\bCVS\b|WALGREENS|RITE AID|DUANE READE|PHARMACY|DENTAL|DENTIST|ORTHODONT|MEDICAL|HOSPITAL|CLINIC|URGENT CARE|PHYSICIAN|LABCORP|QUEST DIAG|OPTOM|EYE CARE|THERAP|ONE MEDICAL|ZOCDOC|GOODRX|\bHIMS\b|\bHERS\b|NURX|DOCTOR|\bMD\b", "Health", "Health"),
    (r"DELTA AIR|UNITED AIRL|AMERICAN AIR|\bAA\.COM\b|SOUTHWEST|JETBLUE|SPIRIT AIRL|FRONTIER AIRL|ALASKA AIR|HAWAIIAN AIR|AIRLINE|AIRWAYS|MARRIOTT|HILTON|HYATT|\bIHG\b|HOLIDAY INN|SHERATON|WESTIN|AIRBNB|\bVRBO\b|EXPEDIA|BOOKING\.COM|HOTELS\.COM|PRICELINE|\bKAYAK\b|\bHERTZ\b|\bAVIS\b|ENTERPRISE RENT|BUDGET RENT|NATIONAL CAR|\bSIXT\b|\bTURO\b|TSA PRE|CLEAR\W*(ME|SECURE)|GLOBAL ENTRY|\bHOTEL\b|\bMOTEL\b|\bINN\b", "Travel", "Travel"),
    (r"TICKETMASTER|LIVE NATION|STUBHUB|SEATGEEK|\bAXS\b|EVENTBRITE|AMC THEAT|\bREGAL\b|CINEMARK|FANDANGO|ALAMO DRAFTHOUSE|BOWLING|TOPGOLF|DAVE & BUSTER|STEAMPOWERED|\bSTEAM\b|NINTENDO|PLAYSTATION|\bXBOX\b|EPIC GAMES|RIOT GAMES|BLIZZARD|ROBLOX|MUSEUM|\bZOO\b|CINEMA|THEATER|THEATRE", "Entertainment", "Entertainment"),
    (r"SALON|BARBER|\bSPA\b|\bNAIL|MASSAGE|SEPHORA|\bULTA\b|GREAT CLIPS|SUPERCUTS|EUROPEAN WAX|DRYBAR", "Personal care", "Personal Care"),
    (r"HOME DEPOT|LOWE'?S|\bIKEA\b|WAYFAIR|BED BATH|CRATE & BARREL|WEST ELM|POTTERY BARN|CONTAINER STORE|ACE HARDWARE|TRUE VALUE|MENARDS|HARBOR FREIGHT|TASKRABBIT|\bANGI\b|HOMEADVISOR|THUMBTACK|PUBLIC STORAGE|EXTRA SPACE|CUBESMART|LIFE STORAGE|U-?HAUL|(?<!CLOUD )STORAGE", "Home", "Home"),
    # money put in at an ATM or a branch is a deposit, not cash taken out
    (r"ATM CASH DEPOSIT", "ATM cash deposit", "Income"),
    (r"ATM CHECK DEPOSIT|MOBILE (CHECK )?DEPOSIT|\bEDEPOSIT\b", "Check deposit", "Income"),
    (r"DEPOSIT MADE IN A BRANCH", "Branch deposit", "Income"),
    (r"\bATM\b|CASH WITHDRAWAL|WITHDRAWAL AT|CASH ADVANCE", "Cash withdrawal", "Cash & ATM"),
    (r"TASTYTRADE|ROBINHOOD|SCHWAB|VANGUARD|WEBULL|COINBASE|E\*TRADE|ETRADE|INTERACTIVE BROKERS", "Brokerage transfer", "Investing"),
    (r"PURCHASE BANK CHECK|CASHIER.?S CHECK|OFFICIAL CHECK", "Cashier's check", "Other"),
    (r"\bIRS\b|US TREASURY|FRANCHISE TAX|DEPT OF REVENUE|DEPARTMENT OF REVENUE|STATE TAX|\bDMV\b|\bCOUNTY OF\b|\bCITY OF\b|\bUSPS\b|PASSPORT", "Government / taxes", "Taxes & Government"),
]
BUILTIN_RULES = [(re.compile(p, re.I), name, cat) for p, name, cat in _RULES]
GENERIC_NAMES = {
    "Restaurant", "Grocery store", "Gas station", "Store", "Health", "Travel", "Entertainment",
    "Personal care", "Home", "Membership", "Software subscription", "AI tool", "Streaming service",
    "Insurer", "Power company", "Electric company", "Utility", "Food delivery", "Transit",
    "Mobile carrier", "Internet provider", "Car / parking / tolls", "Gym / fitness",
    "News subscription", "Gaming subscription", "Government / taxes", "Insurance",
    "Warehouse club membership", "Sportsbook / betting", "Buy now, pay later", "Student loan",
    "Auto loan", "Personal loan", "Cash withdrawal", "Bank account fee", "Card fee",
}

# Payments that move money from a bank account to one of your cards.
CARD_PAYMENT_OUT = re.compile(
    r"(CAPITAL ONE|CAPITALONE|APPLECARD|APPLE CARD|\bGS ?BANK\b|GOLDMAN SACHS|BANK OF AMERICA|BK OF AMER|BANKAMERICA|"
    r"\bPNC\b|WF CREDIT CARD|WELLS FARGO CARD|WELLS FARGO CREDIT|CHASE CREDIT|CHASE CARD|CITI CARD|\bDISCOVER\b|"
    r"AMEX|AMERICAN EXPRESS|SYNCHRONY|SYNCB|AMZ_STORECRD|BARCLAYCARD|CREDIT CARD|CRCARDPMT)"
    r".*(PMT|PAYMENT|PYMT|AUTOPAY|AUTO PAY|CRCARDPMT|E-?PAY|EPAY|ONLINE|MOBILE|BILL PAY|TRANSFER)"
    r"|(PMT|PAYMENT|PYMT|AUTOPAY|AUTO PAY|E-?PAY).*(CAPITAL ONE|APPLECARD|APPLE CARD|BANK OF AMERICA|\bPNC\b|CREDIT CARD|\bGS ?BANK\b)"
    r"|AMZ_STORECRD_PMT",
    re.I,
)
# Payments a card receives.
CARD_PAYMENT_IN = re.compile(
    r"\b(PAYMENT|PYMT|PMT|AUTOPAY|AUTO PAY|AUTOMATIC PAY|THANK YOU|ONLINE PAYMENT|MOBILE PAYMENT|PAYMENT RECEIVED)\b", re.I)
# Money moving between your own accounts.
OWN_TRANSFER = re.compile(
    r"ONLINE TRANSFER|TRANSFER (TO|FROM)|\bXFER\b|FID BKG SVC|FIDELITY|MONEYLINE|\bFBS\b|TO SAVINGS|FROM SAVINGS|"
    r"TO CHECKING|FROM CHECKING|INTERNAL TRANSFER|RECURRING TRANSFER|WIRE TRANS|CREDIT BALANCE REFUND|SAVE AS YOU GO|LAST STATEMENT BAL FROM ACCT", re.I)
# Money a bank account sends to Cash App ("MONEY TRANSFER AUTHORIZED ON 11/03 CASH APP*JORDAN L": the name is whose Cash
# App it went to, usually your own), and Cash App's own line when that money arrives ("Add Cash Deposits"). Both are
# moves of your own money. Where Cash App's activity is here too, what the money paid for shows up there as spending.
TO_CASH_APP = re.compile(r"\bCASH ?APP ?\*", re.I)
ADD_CASH = re.compile(r"^ADD CASH\b", re.I)
CARD_FEE_REVERSAL = re.compile(r"FEE|INTEREST", re.I)

# Category names banks put in their own exports.
BANK_CATEGORY_MAP = {
    "dining": "Dining", "restaurants": "Dining", "food & drink": "Dining", "merchandise": "Shopping",
    "shopping": "Shopping", "gas/automotive": "Gas & Auto", "gas": "Gas & Auto", "automotive": "Gas & Auto",
    "entertainment": "Entertainment", "phone/cable": "Phone", "insurance": "Insurance",
    "health care": "Health", "health": "Health", "medical": "Health", "airfare": "Travel", "airlines": "Travel",
    "lodging": "Travel", "hotels": "Travel", "car rental": "Travel", "other travel": "Travel", "travel": "Travel",
    "fee/interest charge": "Fees & Interest", "interest": "Fees & Interest", "fees & adjustments": "Fees & Interest",
    "internet": "Apps & Software", "grocery": "Groceries", "groceries": "Groceries", "supermarkets": "Groceries",
    "transportation": "Rideshare & Transit", "utilities": "Utilities", "education": "Other",
    "personal": "Personal Care", "home": "Home", "home improvement": "Home",
}

_PREFIXES = re.compile(
    r"^(?:(?:RECURRING )?(?:PURCHASE|PAYMENT|MONEY TRANSFER)(?: INTL)? AUTHORIZED ON \d{2}/\d{2}\s*|"
    r"(?:POS|DEBIT CARD|DBT CRD|CHECKCARD|CHECK CARD|ACH|PREAUTHORIZED|ELECTRONIC|EXTERNAL|DEBIT|VISA|MC)"
    r"(?:\s+(?:PURCHASE|DEBIT|WITHDRAWAL|WEB|PPD|CCD|TEL|PMT|PAYMENT))*\s+(?:\d{4}\s+)?|"
    r"(?:SQ|TST|SP|PP|PAYPAL|BT|PY|IC|SPO|CKO|PMNT|LS|EB|GG|FS)\s?\*\s?)", re.I)
_PEER = re.compile(r"^(ZELLE|VENMO|CASH APP|CASHAPP|APPLE CASH)\s*(?:PAYMENT\s*)?(TO|FROM)?\s*\*?\s*([A-Z][A-Z .'&-]{1,40}?)(?:\s+ON\s+\d|\s+REF\b|\s+CONF\b|\s+FOR\s+\"|\s+\d|$)", re.I)


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "unknown"


def clean_merchant(text: str) -> str:
    """'PURCHASE AUTHORIZED ON 11/02 JOES DINER BROOKLYN NY S3843 CARD 1234' -> 'JOES DINER BROOKLYN'."""
    s = re.sub(r"\s+", " ", text.upper()).strip()
    # A bank's ACH line for a PayPal purchase: "PAYPAL PURCHASE 261122 GODADDY.COM ACME WEB STUDIO LL"
    paypal = re.match(r"^PAYPAL\s+(?:PURCHASE|INST XFER)\s+\d+\s+(\S+)", s)
    if paypal:
        s = paypal.group(1)
    peer = _PEER.match(s)
    if peer:
        who = re.sub(r"\s+", " ", peer.group(3)).strip().title()
        direction = (peer.group(2) or "").lower()
        return f"{peer.group(1).title()} {direction} {who}".replace("  ", " ").strip()
    for _ in range(3):
        stripped = _PREFIXES.sub("", s, count=1).strip()
        if stripped == s:
            break
        s = stripped
    tokens = []
    for tok in s.split(" "):
        if any(ch.isdigit() for ch in tok) or tok in ("#", "CARD", "REF", "ON", "WEB", "ID:", "PPD", "CCD"):
            break
        tok = tok.strip("*#.,-")
        if tok:
            tokens.append(tok)
        if len(tokens) == 3:
            break
    name = " ".join(tokens) or s[:24]
    name = re.sub(r"\.(COM|NET|ORG|IO|CO)\b", "", name)
    return name.title() if name.isupper() else name


@dataclass
class UserRule:
    regex: re.Pattern
    category: str
    name: str | None = None
    account: str | None = None


def rule_warnings(rules, filename: str = "rules.json") -> list[str]:
    """One line for each rule load_user_rules will ignore, in the config check's words (config.py)."""
    out = []
    if not isinstance(rules, list):
        return out
    for i, r in enumerate(rules):
        if not isinstance(r, dict) or not r.get("match"):
            out.append(f"{filename}: rules[{i}] has no \"match\" text, so the rule is ignored.")
        elif r.get("category") not in CATEGORY_GROUPS:
            category = r.get("category")
            if isinstance(category, str):
                out.append(f"{filename}: rules[{i}].category \"{category}\" is not a category the dashboard "
                           "knows, so the rule is ignored.")
            else:
                out.append(f"{filename}: rules[{i}] has no category the dashboard knows, "
                           "so the rule is ignored.")
    return out


def load_user_rules(path: str | Path, warnings: list[str] | None = None) -> list[UserRule]:
    p = Path(path)
    if not p.exists():
        return []
    rows = json.loads(p.read_text()).get("rules", [])
    if warnings is not None:
        warnings.extend(rule_warnings(rows, p.name))
    rules = []
    for r in rows:
        if not r.get("match") or r.get("category") not in CATEGORY_GROUPS:
            continue
        try:
            rx = re.compile(r["match"], re.I)
        except re.error:
            rx = re.compile(re.escape(r["match"]), re.I)
        rules.append(UserRule(rx, r["category"], r.get("name"), r.get("account")))
    return rules


def classify(description: str, amount_cents: int, account_id: str, account_type: str, **kw):
    """Return (merchant, merchant_key, category, kind). A category set in the dashboard always wins."""
    merchant, key, category, kind = _classify(description, amount_cents, account_id, account_type, **kw)
    overrides = kw.get("overrides") or {}
    if key in overrides and overrides[key] != category:
        category = overrides[key]
        kind = kind_for(category)
    return merchant, key, category, kind


def _classify(description: str, amount_cents: int, account_id: str, account_type: str, *,
              bank_category: str | None = None, bank_type: str | None = None,
              merchant_hint: str | None = None, hint_kind: str | None = None,
              user_rules: list[UserRule] = (), overrides: dict[str, str] | None = None):
    text = (description or "").upper()
    hint = (merchant_hint or "").upper()
    overrides = overrides or {}

    builtin = next(((n, c) for rx, n, c in BUILTIN_RULES if rx.search(text) or (hint and rx.search(hint))), None)
    if _PEER.match(" ".join(text.split())):
        builtin = None  # a memo like "ANTHROPIC" on a Zelle is not a charge from that company
    # A brand rule names the merchant ("Netflix"); a bucket rule ("Restaurant") only sets the
    # category, so the real name is kept and different places stay apart.
    merchant = builtin[0] if builtin and builtin[0] not in GENERIC_NAMES else clean_merchant(hint or text)
    category = None

    user = next((r for r in user_rules
                 if (r.account is None or r.account == account_id) and (r.regex.search(text) or (hint and r.regex.search(hint)))), None)
    if user:
        merchant = user.name or merchant
        category = user.category
    key = slug(merchant)

    if key in overrides:
        category = overrides[key]
    if category:
        return merchant, key, category, kind_for(category)

    # Structure: payments, transfers, investing, income.
    if hint_kind == "investing":
        return merchant, key, "Investing", "investing"
    if hint_kind == "transfer":
        return merchant, key, "Card Payment" if account_type == "credit" else "Transfer", "transfer"
    if hint_kind == "income":
        return merchant, key, "Income", "income"
    if account_type == "credit" and amount_cents > 0 and CARD_PAYMENT_IN.search(text) and not CARD_FEE_REVERSAL.search(text):
        return "Card payment", "card-payment", "Card Payment", "transfer"
    if account_type != "credit" and amount_cents < 0 and CARD_PAYMENT_OUT.search(text):
        return "Card payment", "card-payment", "Card Payment", "transfer"
    # The key stays the payee's own ("cash-app-jordan-l"): it is how a bank sync knows a CSV's line is the same one.
    if account_type != "credit" and amount_cents < 0 and TO_CASH_APP.search(text):
        return "To your Cash App", key, "Transfer", "transfer"
    if account_type != "credit" and amount_cents > 0 and ADD_CASH.match(text):
        return "Added from your bank", key, "Transfer", "transfer"
    if OWN_TRANSFER.search(text):
        return "Transfer", "transfer", "Transfer", "transfer"
    if bank_type and bank_type.lower() == "interest":
        return "Interest charged", slug("Interest charged"), "Fees & Interest", "spend"

    if builtin:
        category = builtin[1]
    elif bank_category in CATEGORY_GROUPS:
        category = bank_category
    elif bank_category and bank_category.strip().lower() in BANK_CATEGORY_MAP:
        category = BANK_CATEGORY_MAP[bank_category.strip().lower()]

    if amount_cents > 0 and account_type != "credit" and category in (None, "Other"):
        return merchant, key, "Income", "income"
    category = category or "Other"
    return merchant, key, category, kind_for(category)
