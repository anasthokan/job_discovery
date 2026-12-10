GREENHOUSE_BOARDS = [
    "stripe",
    "airbnb",
    "discord",
    "figma",
    "cloudflare",
    "databricks",
    "reddit",
    "dropbox",
    "pinterest",
    "instacart",
    "robinhood",
    "coinbase",
    "gitlab",
    "hashicorp",
    "mongodb",
    "datadog",
    "snowflake",
    "twilio",
    "okta",
    "shopify",
    "doordash",
    "lyft",
    "spotify",
    "block",
    "affirm",
    "plaid",
    "brex",
    "airtable",
    "asana",
    "duolingo",
    "zendesk",
    "hubspot",
    "cloudkitchens",
    "rippling",
    "scaleai",
    "anduril",
    "chime",
    "sofi",
    "nvidia",
    "anthropic",
    "flexport",
    "gusto",
    "calendly",
    "intercom",
    "coursera",
    "elastic",
    "confluent",
    "sentry",
    "checkr",
    "carta",
    "lattice",
    "mozilla",
    "github",
    "zapier",
    "pagerduty",
    "1password",
    "cruise",
    "webflow",
    "postman",
    "grammarly",
]

LEVER_COMPANIES = [
    "canva",
    "palantir",
    "andurilindustries",
    "betterment",
    "goto",
    "sketch",
    "nubank",
    "wayfair",
    "box",
    "mixpanel",
    "faire",
    "whatnot",
    "nextdoor",
    "eventbrite",
    "thumbtack",
    "opendoor",
    "redfin",
    "creditkarma",
    "amplitude",
    "loom",
]

ASHBY_BOARDS = [
    "notion",
    "linear",
    "vercel",
    "ramp",
    "mercury",
    "retool",
    "posthog",
    "supabase",
    "clerk",
    "sourcegraph",
    "launchdarkly",
    "statsig",
    "workos",
    "persona",
    "fivetran",
    "hex",
    "modal",
    "togetherai",
    "perplexity",
    "anysphere",
    "neon",
    "planetscale",
    "airbyte",
    "replicate",
    "openai",
]

SMARTRECRUITERS_COMPANIES = [
    "Visa",
    "Wix",
    "McAfee",
    "Ikea",
]

WORKABLE_ACCOUNTS = [
    "doist",
    "buffer",
    "hotjar",
    "close",
    "kraken",
    "helpscout",
]

# Public Workday career sites: host + tenant + site from the careers URL.
WORKDAY_BOARDS = [
    {
        "host": "nvidia.wd5.myworkdayjobs.com",
        "tenant": "nvidia",
        "site": "NVIDIAExternalCareerSite",
        "company": "NVIDIA",
    },
    {
        "host": "salesforce.wd12.myworkdayjobs.com",
        "tenant": "salesforce",
        "site": "External_Career_Site",
        "company": "Salesforce",
    },
    {
        "host": "adobe.wd5.myworkdayjobs.com",
        "tenant": "adobe",
        "site": "external_experienced",
        "company": "Adobe",
    },
    {
        "host": "workday.wd5.myworkdayjobs.com",
        "tenant": "workday",
        "site": "Workday",
        "company": "Workday",
    },
    {
        "host": "autodesk.wd1.myworkdayjobs.com",
        "tenant": "autodesk",
        "site": "Ext",
        "company": "Autodesk",
    },
    {
        "host": "paypal.wd1.myworkdayjobs.com",
        "tenant": "paypal",
        "site": "jobs",
        "company": "PayPal",
    },
    {
        "host": "intel.wd1.myworkdayjobs.com",
        "tenant": "intel",
        "site": "External",
        "company": "Intel",
    },
    {
        "host": "redhat.wd5.myworkdayjobs.com",
        "tenant": "redhat",
        "site": "Jobs",
        "company": "Red Hat",
    },
    {
        "host": "ebay.wd5.myworkdayjobs.com",
        "tenant": "ebay",
        "site": "apply",
        "company": "eBay",
    },
    {
        "host": "boeing.wd1.myworkdayjobs.com",
        "tenant": "boeing",
        "site": "EXTERNAL_CAREERS",
        "company": "Boeing",
    },
    {
        "host": "hp.wd5.myworkdayjobs.com",
        "tenant": "hp",
        "site": "ExternalCareerSite",
        "company": "HP",
    },
]

BAMBOOHR_BOARDS = [
    "flyio",
    "d1g1t",
    "zendesk",
    "g2",
]

RECRUITEE_COMPANIES = [
    "bunq",
    "helloprint",
    "effectory",
]

BREEZY_BOARDS = [
    "breezy",
    "beli",
]

PERSONIO_BOARDS = [
    "deskbird",
    "westwing",
    "personio-gmbh",
]

# Public Pinpoint careers: https://{slug}.pinpointhq.com/postings.json
PINPOINT_BOARDS = [
    "clearview",
    "cgt",
    "continentalserves",
    "receptive",
    "akoya-careers",
    "workwithus",
    "oaknorth",
    "thoughtmachine",
    "deel",
]

# Public Teamtailor careers: https://{host}/jobs.json (includes .na. regional hosts)
TEAMTAILOR_BOARDS = [
    "teamsharesinc.na.teamtailor.com",
    "maxusacorp.na.teamtailor.com",
    "fonrochelightingamerica.na.teamtailor.com",
    "veoneerus.teamtailor.com",
    "career.teamtailor.com",
    "oatly.teamtailor.com",
    "proxima.teamtailor.com",
    "savills.teamtailor.com",
    "polestar.teamtailor.com",
    "tibber.teamtailor.com",
    "storytel.teamtailor.com",
    "mintos.teamtailor.com",
]

WWR_FEEDS = [
    "https://weworkremotely.com/categories/remote-programming-jobs.rss",
    "https://weworkremotely.com/categories/remote-devops-sysadmin-jobs.rss",
    "https://weworkremotely.com/categories/remote-product-jobs.rss",
    "https://weworkremotely.com/categories/remote-design-jobs.rss",
]

REMOTECO_FEED = "https://remote.co/remote-jobs/feed/"

# Public Dover careers slugs (no auth). The jobs route takes the board id, so
# the spider resolves /api/v1/careers-page-slug/{slug} and then reads
# /api/v1/careers-page/{id}/jobs. These slugs answered that lookup.
DOVER_SLUGS = [
    "habit",
    "getnexus",
    "ko-br",
    "thirdchair",
    "growthbook",
    "rotabull",
    "joindebbie",
    "permitflow",
    "uma",
]

# JazzHR / Resumator company slugs. Same value used by the embed widget
# https://app.jazz.co/widgets/basic/create/{slug} and the no-auth XML export
# https://app.jazz.co/feeds/export/jobs/{slug} (and {slug}.applytojob.com).
JAZZHR_SLUGS = [
    "intellipro",
    "cvhcare",
    "zotecpartners",
    "billergenie",
    "foodchainidgroupinc",
    "prometheusfederalservices",
    "vdsconsultinggroup",
    "cinter",
    "evidencebasedassociates",
    "superordinarytalentllc",
]
