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

# Public Homerun careers. {slug}.homerun.co/api/jobs is the HTML board, not JSON.
# The no-auth feed is https://feed.homerun.co/{slug}. These tenants currently
# publish United States roles.
HOMERUN_BOARDS = [
    {"slug": "lacabra", "company": "La Cabra"},
    {"slug": "secfi", "company": "Secfi"},
    {"slug": "ohohohai", "company": "ohohoh.ai"},
    {"slug": "thoughtly", "company": "Thoughtly"},
    {"slug": "abstract-security", "company": "Abstract Security"},
]

# Public Rippling ATS boards: https://ats.rippling.com/api/v2/board/{slug}/jobs
RIPPLING_BOARDS = [
    {"slug": "rippling", "company": "Rippling"},
    {"slug": "carbon-health", "company": "Carbon Health"},
    {"slug": "petfolk", "company": "Petfolk"},
    {"slug": "barrys-careers", "company": "Barry's"},
    {"slug": "nws", "company": "National Water Services"},
    {"slug": "joinroot", "company": "Root Insurance"},
    {"slug": "vulcanforms", "company": "VulcanForms"},
    {"slug": "aalo-atomics", "company": "Aalo Atomics"},
    {"slug": "daloopa", "company": "Daloopa"},
    {"slug": "slangai", "company": "Slang AI"},
    {"slug": "havenlybrands", "company": "Havenly"},
    {"slug": "gofishdigital", "company": "Go Fish Digital"},
]

# Public Gem boards. jobs.gem.com/api/public/v1/boards/{slug}/jobs returns 404.
# The no-auth JSON list is https://api.gem.com/job_board/v0/{slug}/job_posts/
GEM_BOARDS = [
    {"slug": "gem", "company": "Gem"},
    {"slug": "bilt", "company": "Bilt Rewards"},
    {"slug": "productboard", "company": "Productboard"},
    {"slug": "nominal", "company": "Nominal"},
    {"slug": "onesignal-ats", "company": "OneSignal"},
    {"slug": "groq", "company": "Groq"},
    {"slug": "11x-ai", "company": "11x"},
    {"slug": "modular", "company": "Modular"},
    {"slug": "littlebird", "company": "Littlebird"},
    {"slug": "retool", "company": "Retool"},
    {"slug": "hadrian", "company": "Hadrian"},
    {"slug": "chef-robotics", "company": "Chef Robotics"},
]

# Public Join.com boards. api.join.com/v2/companies/{slug}/jobs is not a public
# route. The careers page publishes the numeric company id, then
# POST https://join.com/candidate-api/graphql lists the jobs.
JOIN_BOARDS = [
    {"slug": "allocator", "company": "Allocator One Group"},
    {"slug": "telusinternational", "company": "TELUS Digital"},
    {"slug": "mgid", "company": "MGID"},
    {"slug": "akvelonus", "company": "Akvelon"},
    {"slug": "join", "company": "JOIN"},
]

# Public Manatal career pages. The list route is
# https://api.careers-page.com/open/v1/career-pages/{slug}/job-posts
MANATAL_BOARDS = [
    {"slug": "legacystaffingsol", "company": "Legacy Staffing"},
    {"slug": "ttn", "company": "Thomas Talent Network"},
    {"slug": "deploy", "company": "DEPLOY"},
    {"slug": "nurta-hhc-staffing", "company": "Nurta HHC Staffing"},
]

# Public HireHive tenants. https://{slug}.hirehive.com/api/v2/jobs
HIREHIVE_BOARDS = [
    {"slug": "redo", "company": "Redo"},
]

# Public Jobvite XML feeds. company_id is the getCompanyId() value on the
# careers site, not the URL slug. https://app.jobvite.com/CompanyJobs/Xml.aspx?c=
JOBVITE_BOARDS = [
    {"company_id": "qKr9VfwZ", "company": "Nutanix"},
]

# Public Paylocity boards. Jobs are embedded as window.pageData on the All page.
# The job link is /Recruiting/Jobs/Details/{JobId}/{slug}.
PAYLOCITY_BOARDS = [
    {
        "host": "2000recruiting.paylocity.com",
        "guid": "e2bcef5a-b6e5-4c5a-8fdd-c4da179dd98c",
        "slug": "Paylocity",
        "company": "Paylocity",
    },
    {
        "host": "recruiting.paylocity.com",
        "guid": "71dd2780-25a5-421a-9c99-959c6be49e8c",
        "slug": "Zhone-Technologies-Inc",
        "company": "Zhone Technologies",
    },
]

# Public Zoho Recruit career sites.
# https://{host}/recruit/v2/public/Job_Openings?pagename={page}
ZOHO_BOARDS = [
    {"host": "careers.zohocorp.com", "page": "Careers", "company": "Zoho"},
]
