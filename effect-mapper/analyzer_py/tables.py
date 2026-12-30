# ruff: noqa: E501  long rows are easier to compare than wrapped ones
"""What is known about libraries, as data: hosts, method names, and names that do nothing outside."""

import re
import sys

W = str.split


def names(*types):
    return {n for t in types for n in dir(t) if not n.startswith("__")}


STR = names(str, bytes)
BOX = names(list, dict, set, tuple, frozenset)
PATHPURE = set(
    W(
        "joinpath with_suffix with_name with_stem relative_to resolve absolute expanduser as_posix"
        " is_absolute match is_relative_to as_uri full_match with_segments"
    )
)
PATHATTR = set(W("parent parents name stem suffix suffixes parts root anchor drive"))
PATHREAD = set(W("read_text read_bytes iterdir glob rglob readlink"))
PATHMETA = set(W("exists is_file is_dir stat lstat is_symlink samefile is_mount owner"))
PATHWRITE = set(
    W("write_text write_bytes mkdir touch unlink rmdir symlink_to hardlink_to chmod rename")
)
MISC = set(
    W(
        "isoformat strftime total_seconds timestamp date time astimezone weekday isoweekday timetuple"
        " group groups groupdict span start end search match fullmatch findall finditer sub"
        " model_dump model_dump_json dict json model_copy copy model_validate model_validate_json"
        " parse_obj parse_raw model_json_schema schema schema_json construct model_construct"
        " info debug warning warn error exception critical log isEnabledFor setLevel addHandler"
        " item tolist astype reshape mean sum max min std flatten numpy cpu shape head tail"
        " done cancelled cancel result set_result set_exception add_done_callback is_set set wait"
        " acquire release locked notify notify_all put_nowait get_nowait task_done qsize empty full"
        " hexdigest digest quantize as_tuple bit_length to_dict to_json asdict as_dict"
        " raise_for_status getvalue fileno isatty flush readable writable seekable seek tell"
        " most_common elements total subtract appendleft popleft rotate getroot"
        " find_all select select_one find_next find_parent get_text decompose extract prettify"
        " replace_with new_tag find_next_sibling find_previous next_siblings insert_before"
        " insert_after wrap unwrap has_attr iterdescendants iterfind itertext xpath cssselect"
        " fetchall fetchone mappings scalars first all one one_or_none scalar scalar_one"
        " scalar_one_or_none keys fetchmany rowcount next __next__ __anext__ throw asend"
        " __class__ __name__ __dict__ iter_content iter_lines aiter_lines aiter_bytes iter_bytes"
        " aiter_text iter_text aread text content read_bytes_ stop to_list to_pydict to_pylist reconfigure walk"
    )
)
PURE_METHODS = STR | BOX | PATHPURE | PATHATTR | MISC
METHODS = PURE_METHODS | PATHREAD | PATHMETA | PATHWRITE | {"open"}

# On a value that was only computed, these may still reach outside; other names are taken to be harmless.
OUTWARD = re.compile(
    r"_?(async_|a)?(send|execute|post|put|publish|upload|download|connect|request|fetch|invoke|call_tool|query"
    r"|insert|save|write|delete|create|start|run|launch|goto|click|navigate|apply|patch|submit|spawn"
    r"|unlink|remove_|rename|mkdir|rmtree|call_(api|remote|async|sync|service)|push|pull|deploy|install"
    r"|kill|terminate|stop_|import_|track|capture|report|emit|notify|sync|clone|checkout|commit|scrape"
    r"|crawl|generate|synthesize|transcribe|embed|chat|complete|ask|perform|process_|handle|dispatch)(_|$)"
)
OUTWARD_NOT = set(W("write writelines start stop put create_function commit handle"))

HTTP = set(
    W(
        "requests httpx httpx2 aiohttp urllib3 niquests httpcore curl_cffi requests_oauthlib cloudscraper"
        " requests_html httplib2 requests_cache treq grequests primp tls_client authlib"
        " requests_toolbelt aiohttp_retry httpx_retries pip_system_certs"
    )
)
# Roots whose calls reach nothing outside, or nothing that a record names.
PURE = set(
    W(
        "typing_extensions pydantic pydantic_settings pydantic_core numpy yaml bs4 lxml markdownify"
        " markdown html2text readabilipy readability jinja2 dateutil pytz tzlocal rich"
        " colorama tabulate attr attrs structlog tenacity cachetools humanize jsonschema toml tomli"
        " tomlkit tomli_w ruamel orjson ujson simplejson regex sqlparse sqlglot networkx sympy scipy"
        " sklearn markdown_it pygments mcp fastmcp starlette fastapi anyio sniffio packaging jwt"
        " cryptography nacl certifi charset_normalizer chardet prometheus_client psutil six"
        " more_itertools sortedcontainers rapidfuzz fuzzywuzzy thefuzz Levenshtein jmespath"
        " jsonpath_ng dacite marshmallow cattrs isodate croniter validators email_validator"
        " phonenumbers nltk tree_sitter black pyparsing parso libcst astroid pint uncertainties"
        " mpmath shapely pyproj ulid nanoid xmltodict defusedxml aiolimiter asyncio_throttle"
        " aiocache async_lru httpx_sse uvicorn uvloop setproctitle backoff retry retrying stamina"
        " limits ratelimit pyrate_limiter exceptiongroup async_timeout deprecated wrapt decorator"
        " mcp_types jsonref referencing deepdiff dotty_dict box munch addict glom toolz cytoolz"
        " pendulum arrow maya dateparser babel inflect inflection slugify unidecode ftfy langdetect"
        " tokenizers tokenize_rt pathspec wcmatch fnmatch gitignore_parser jaraco typeguard beartype"
        " annotated_types msgspec mashumaro returns result expression pyarrow polars_lts hypothesis"
        " tree_sitter_languages grep_ast textdistance jellyfish nest_asyncio"
        " asyncstdlib aioitertools aiostream janus blinker pyee transitions statemachine pluggy"
        " importlib_metadata importlib_resources zipp platformdirs appdirs xdg semver natsort bitarray"
        " crcmod base58 bech32 ecdsa rsa pyasn1 passlib bcrypt argon2 itsdangerous werkzeug"
        " google.auth.exceptions google.protobuf google.rpc botocore.exceptions sensai"
        " docstring_parser griffe pydantic_extra_types whenever pycountry mdformat commonmark mistune"
        " latex2mathml sympy z3 ortools matplotlib_inline cssselect soupsieve tinycss2 html5lib"
        " vl_convert altair pydash funcy oslo_concurrency overrides zope interrogate wasabi"
        " prompt_toolkit questionary termcolor tqdm alive_progress halo yaspin loguru_config bleach"
        " nh3 linkify_it mdit_py_plugins unidiff whatthepatch diff_match_patch patch_ng jiter"
        " opentelemetry logfire flask flask_cors quart sanic alembic key_value glide_shared pglast win32api win32file win32security win32con win32event win32process pywintypes ntsecuritycon msvcrt winerror wrapt_timeout sqlite_vec truststore protego python_multipart multipart sse_starlette brotli zstandard lz4 snappy h2 h11 hpack"
        " icalendar vobject recurring_ical_events ics caldav_types tomllib graphql_core graphql"
        " setuptools pkg_resources distutils Crypto Cryptodome OpenSSL pem jose joserfc uuid6"
    )
)
STDLIB = set(sys.stdlib_module_names)

READV = re.compile(
    r"(a|async)?_?(get|gets|list|lists|describe|fetch|read|retrieve|search|find|query|count|head|exists"
    r"|check|view|show|lookup|download|iter|iterate|stream|scan|select|info|history|is|has|poll|watch"
    r"|status|ls|stat|paginate|paginator|load|wait|whoami|me|members|export|open|filter|batch_get|test"
    r"|validate|verify|ping|collect|aggregate|sample|estimate|recommend|discover|peek|tail|logs|log"
    r"|top|stats|inspect|explain|preview|current|latest|all|first|walk|diff|compare|dump|jql|cql"
    r"|enhanced_jql|user|users|projects|project|issue|labels|page|myself|space|details|metadata)(_|$)"
)
WRITEV = re.compile(
    r"(a|async)?_?(create|update|delete|add|remove|set|put|post|send|insert|upsert|patch|edit|replace"
    r"|upload|run|start|stop|invoke|publish|merge|close|modify|move|copy|rename|write|save|append|clear"
    r"|enable|disable|attach|detach|assign|unassign|approve|reject|cancel|trigger|submit|execute|apply"
    r"|restart|reboot|terminate|scale|import|register|deregister|subscribe|unsubscribe|archive|restore"
    r"|lock|unlock|rollback|deploy|push|index|generate|complete|embed|translate|transcribe|rerank|chat"
    r"|completion|completions|converse|reply|react|pin|unpin|invite|kick|join|leave|mark|star|unstar"
    r"|fork|commit|transition|link|unlink|issue_create|make|build|install|uninstall|pull|kill|pause"
    r"|unpause|prune|tag|untag|grant|revoke|drop|flush|purge|reset|refresh|authenticate|login|logout"
    r"|request|call|predict|process|scrape|crawl|extract|map|resume|retry|abort|release|connect|toggle"
    r"|transfer|exec|signal|resize|wait_and_|drain|cordon|uncordon|evict|bulk|sync|batch|tool|ask|place"
    r"|convert|text_to|speech|synthesize|compose|design|cancel|liquidate|respond|answer|notify)(_|$)"
)

# host, read: names that are a GET; post: everything is a POST; pure: names that send nothing
SDK = {
    "openai": {"host": "api.openai.com", "read": r"(retrieve|list|content)", "write": r"."},
    "anthropic": {"host": "api.anthropic.com", "read": r"(retrieve|list)", "write": r"."},
    "groq": {"host": "api.groq.com", "post": 1},
    "mistralai": {"host": "api.mistral.ai", "post": 1},
    "cohere": {"host": "api.cohere.com", "post": 1},
    "google.genai": {
        "host": "generativelanguage.googleapis.com",
        "read": r"(get|list|download)",
        "write": r".",
    },
    "google.generativeai": {
        "host": "generativelanguage.googleapis.com",
        "read": r"(get|list)",
        "write": r"(generate|send|embed|count|upload|start_)",
        "pure": r"(configure|GenerativeModel|start_chat)",
    },
    "litellm": {
        "host": "<configured>",
        "write": r"a?(completion|embedding|transcription|speech|image)",
    },
    "voyageai": {"host": "api.voyageai.com", "post": 1},
    "replicate": {"host": "api.replicate.com", "read": r"(get|list)", "write": r"."},
    "together": {"host": "api.together.xyz", "post": 1},
    "ollama": {"host": "localhost", "read": r"(list|show|ps)$", "write": r"."},
    "huggingface_hub": {"host": "huggingface.co"},
    "elevenlabs": {
        "host": "api.elevenlabs.io",
        "read": r"(get|list|search)",
        "write": r"(outbound|simulate|video_to|music|convert|create|compose|add|text_to|design|update|delete|separate|clone|save|stream)",
    },
    "slack_sdk": {
        "host": "slack.com",
        "read": r"(\w+_(list|info|history|replies|members|get|test|search)|search_\w+)$",
        "write": r"\w+_\w+|api_call",
    },
    "slack_bolt": {"host": "slack.com", "post": 1},
    "notion_client": {"host": "api.notion.com", "read": r"(retrieve|list|me)", "write": r"."},
    "github": {"host": "api.github.com"},
    "github3": {"host": "api.github.com"},
    "gitlab": {
        "host": "gitlab.com",
        "conf": 1,
        "read": r"(get|list|raw|tree|blob|trace|auth|search|diff)",
    },
    "atlassian": {"host": "<configured>"},
    "jira": {"host": "<configured>"},
    "jenkins": {
        "host": "<configured>",
        "read": r"(get|jobs_count|plugins_count|is_|check|assert_|wait_for|job_exists|debug)",
        "write": r".",
        "pure": r"\w*Exception$",
    },
    "jenkinsapi": {"host": "<configured>"},
    "linear_sdk": {"host": "api.linear.app", "post": 1},
    "stripe": {
        "host": "api.stripe.com",
        "read": r"(retrieve|list|search|auto_paging)",
        "write": r".",
    },
    "tavily": {"host": "api.tavily.com", "post": 1},
    "exa_py": {"host": "api.exa.ai", "post": 1},
    "firecrawl": {"host": "api.firecrawl.dev", "read": r"(get|check)", "write": r"."},
    "scrapegraph_py": {"host": "api.scrapegraphai.com", "read": r"get", "write": r"."},
    "serpapi": {"host": "serpapi.com", "read": r"(get|search)"},
    "duckduckgo_search": {"host": "duckduckgo.com", "read": r"."},
    "ddgs": {"host": "duckduckgo.com", "read": r"."},
    "wikipedia": {"host": "en.wikipedia.org", "read": r".", "pure": r"set_"},
    "wikipediaapi": {"host": "en.wikipedia.org", "read": r"."},
    "yfinance": {
        "host": "query2.finance.yahoo.com",
        "read": r".",
        "attrs": 1,
        "pure": r"(Ticker|Tickers|set_tz)",
    },
    "arxiv": {
        "host": "export.arxiv.org",
        "read": r"(results|download)",
        "pure": r"(Search|Client)$",
    },
    "youtube_transcript_api": {
        "host": "www.youtube.com",
        "read": r"(get|list|fetch|find|translate)",
    },
    "pytube": {"host": "www.youtube.com", "read": r"."},
    "praw": {"host": "www.reddit.com"},
    "asyncpraw": {"host": "www.reddit.com"},
    "tweepy": {"host": "api.twitter.com"},
    "discord": {"host": "discord.com"},
    "telegram": {"host": "api.telegram.org", "post": 1},
    "telethon": {"host": "*.telegram.org", "post": 1},
    "pyrogram": {"host": "*.telegram.org", "post": 1},
    "twilio": {"host": "api.twilio.com", "read": r"(fetch|list|stream)"},
    "sendgrid": {"host": "api.sendgrid.com", "post": 1},
    "resend": {"host": "api.resend.com"},
    "spotipy": {
        "host": "api.spotify.com",
        "read": r"(search|current|track|album|artist|playlist(?!_(add|remove|change|upload))|me$|audio"
        r"|devices|recommend|categories|new_releases|queue$|user(?!_playlist_(create|add|remove)))",
        "write": r".",
    },
    "dropbox": {"host": "api.dropboxapi.com", "post": 1},
    "boxsdk": {"host": "api.box.com"},
    "msal": {"host": "login.microsoftonline.com", "read": r"get_accounts", "write": r"acquire"},
    "msgraph": {"host": "graph.microsoft.com"},
    "O365": {"host": "graph.microsoft.com"},
    "azure.identity": {"host": "login.microsoftonline.com", "write": r"get_token"},
    "azure.devops": {"host": "dev.azure.com"},
    "msrest": {"host": "dev.azure.com"},
    "azure.mgmt": {"host": "management.azure.com"},
    "azure.storage": {"host": "*.core.windows.net"},
    "azure.keyvault": {"host": "*.vault.azure.net"},
    "azure.monitor": {"host": "api.loganalytics.io"},
    "azure.search": {"host": "*.search.windows.net"},
    "azure.kusto": {"host": "*.kusto.windows.net", "post": 1},
    "azure": {"host": "<configured>"},
    "kubernetes": {
        "host": "<configured>",
        "read": r"(list|read|get|query|watch|stream|search)",
        "pure": r"(V\d|[A-Z]\w*(Meta|Spec|Options|Body)$|set_default|api_client|sanitize|Configuration)",
    },
    "kubernetes_asyncio": {"host": "<configured>", "read": r"(list|read|get|query|watch|stream)"},
    "docker": {
        "host": "localhost",
        "note": "the Docker service on this machine",
        "read": r"(get|list|logs|top|stats|inspect|info|version|df|search|diff|events|ping|history|attrs|port)",
    },
    "aiodocker": {"host": "localhost", "note": "the Docker service on this machine"},
    "podman": {"host": "localhost", "note": "the Podman service on this machine"},
    "datadog_api_client": {"host": "api.datadoghq.com"},
    "sentry_sdk": {
        "host": "sentry.io",
        "write": r"(capture|flush)",
        "pure": r"(init|set_|start_|configure|push|new_|add_|get_)",
        "quiet": 1,
    },
    "posthog": {"host": "us.i.posthog.com", "write": r"(capture|identify|alias|flush|shutdown)"},
    "langfuse": {"host": "cloud.langfuse.com", "conf": 1},
    "mlflow": {
        "host": "<configured>",
        "read": r"(get|list|download|load|_)",
        "write": r"(search|log|create|delete|set|register|update|start|end|transition|restore|rename|copy)",
    },
    "wandb": {"host": "api.wandb.ai"},
    "dbtsl": {"host": "<configured>"},
    "databricks": {"host": "<configured>"},
    "qdrant_client": {"host": "<configured>"},
    "shopify": {"host": "*.myshopify.com"},
    "hubspot": {"host": "api.hubapi.com"},
    "simple_salesforce": {"host": "*.salesforce.com"},
    "zendesk": {"host": "*.zendesk.com"},
    "todoist_api_python": {"host": "api.todoist.com"},
    "trello": {"host": "api.trello.com"},
    "asana": {"host": "app.asana.com"},
    "airtable": {"host": "api.airtable.com"},
    "pyairtable": {"host": "api.airtable.com"},
    "gspread": {
        "host": "sheets.googleapis.com",
        "read": r"(open|get|row_values|col_values|worksheet|find|cell|range|list|acell)",
    },
    "googlemaps": {"host": "maps.googleapis.com", "read": r"."},
    "geopy": {"host": "nominatim.openstreetmap.org", "read": r"(geocode|reverse)"},
    "alpaca": {
        "host": "api.alpaca.markets",
        "read": r"get",
        "write": r"(submit|cancel|close|replace|create|update|delete|add|remove|exercise)",
        "pure": r"\w*Request$",
    },
    "binance": {"host": "api.binance.com"},
    "ccxt": {"host": "<configured>", "read": r"(fetch|load)"},
    "tushare": {"host": "api.tushare.pro", "post": 1},
    "akshare": {"host": "*", "read": r"."},
    "openapi_client": {"host": "<configured>"},
    "homeassistant_api": {"host": "<configured>"},
    "zeroconf": {"host": "<configured>"},
    "opik": {"host": "www.comet.com", "conf": 1},
    "zep_cloud": {"host": "api.getzep.com"},
    "mem0": {"host": "<configured>", "pure": r"from_config"},
    "composio": {"host": "backend.composio.dev"},
    "e2b": {"host": "api.e2b.dev"},
    "e2b_code_interpreter": {"host": "api.e2b.dev", "post": 1},
    "tableauserverclient": {"host": "<configured>"},
    "volcenginesdkcore": {"host": "open.volcengineapi.com", "post": 1},
    "volcengine": {"host": "open.volcengineapi.com", "post": 1},
    "alibabacloud_tea_openapi": {"host": "*.aliyuncs.com", "post": 1},
    "aliyunsdkcore": {"host": "*.aliyuncs.com", "post": 1},
    "tencentcloud": {"host": "*.tencentcloudapi.com", "post": 1},
    "xmlrpc": {"host": "<configured>", "post": 1},
    "pylast": {"host": "ws.audioscrobbler.com"},
    "polygon": {"host": "api.polygon.io", "read": r"."},
    "apify_client": {"host": "api.apify.com"},
    "pinecone": {"host": "api.pinecone.io"},
    "redis_entraid": {
        "host": "login.microsoftonline.com",
        "write": r"create_from",
        "note": "only with a Microsoft Entra sign-in",
    },
    "tiktoken": {
        "host": "openaipublic.blob.core.windows.net",
        "keeps": "$TMPDIR/data-gym-cache/*",
        "read": r"(get_encoding|encoding_for_model)",
        "pure": r"(encode|decode|n_vocab|name|eot|list_)",
        "note": "fetches its word list on first use",
    },
    "tree_sitter_language_pack": {
        "host": "github.com",
        "keeps": "~/.cache/tree-sitter-language-pack/*",
        "read": r"get_",
        "pure": r"(Supported|available|has_)",
        "note": "downloads the grammar on first use",
    },
    "bedrock_agentcore": {"host": "bedrock-agentcore.amazonaws.com", "post": 1},
    "alibabacloud": {"host": "*.aliyuncs.com", "post": 1, "pure": r"\w*(Request|Config|Options)$"},
    "elasticsearch": {
        "host": "<configured>",
        "read": r"(get|exists|info|ping|cat|health|stats|field_caps|settings|mapping|alias|list|describe"
        r"|m?search|count|mget|esql|sql|query|scroll|explain|termvectors|knn)",
        "write": r".",
        "db": 1,
    },
    "opensearchpy": {
        "host": "<configured>",
        "read": r"(get|exists|info|ping|cat|health|stats|settings|mapping|alias|list|describe|indices"
        r"|shards|segments|nodes|hot_threads|allocation|pending|recovery|m?search|count|mget|scroll|explain)",
        "write": r".",
        "db": 1,
    },
    "fastembed": {
        "host": "huggingface.co",
        "keeps": "$TMPDIR/fastembed_cache/*",
        "onnx": 1,
        "read": r"(TextEmbedding|SparseTextEmbedding)$",
        "pure": r"(embed|query_embed|passage_embed|list_supported|_)",
        "note": "downloads the model on first use",
    },
    "sentence_transformers": {
        "host": "huggingface.co",
        "keeps": "~/.cache/huggingface/*",
        "read": r"(SentenceTransformer|CrossEncoder)$",
        "pure": r"(encode|predict|similarity|util|get_)",
        "note": "downloads the model on first use",
    },
}

SQLDB = set(
    W(
        "psycopg psycopg2 psycopg_pool asyncpg pymysql MySQLdb mysql aiomysql asyncmy mariadb sqlite3"
        " aiosqlite apsw duckdb clickhouse_connect clickhouse_driver snowflake pyodbc pymssql"
        " oracledb cx_Oracle trino prestodb pyhive vertica_python redshift_connector sqlalchemy"
        " sqlmodel databricks.sql ibm_db hdbcli firebirdsql cassandra peewee tortoise records"
        " libsql_client pysqlite3 taos doris pyathena chdb kdbai_client pyexasol jaydebeapi"
        " aioodbc asyncio_mysql psycopg_binary turbodbc adbc_driver_manager questdb starrocks"
    )
)
FILEDB = set(W("sqlite3 aiosqlite apsw duckdb pysqlite3 chdb"))
NOSQL = {
    "pymongo": r"(find|aggregate|count|distinct|estimated|list|get|watch|index_information|server_info|command)",
    "motor": r"(find|aggregate|count|distinct|estimated|list|get|watch|index_information|command)",
    "redis": r"(get|mget|hget|hgetall|hmget|hkeys|hvals|hexists|hlen|keys|scan|exists|ttl|pttl|type|llen"
    r"|lrange|lindex|smembers|sismember|scard|sinter|sunion|sdiff|srandmember|zrange|zrevrange|zscore"
    r"|zcard|zcount|zrank|xrange|xrevrange|xlen|xread|xinfo|info|ping|dbsize|strlen|getrange|memory"
    r"|client_list|config_get|slowlog|search|hscan|sscan|zscan|hrandfield|ft_list|execute_command|pubsub"
    r"|geo(dist|pos|search|hash|radius)|object|dump|randomkey|bitcount|getbit|json_get|arr|obj|nummincr"
    r"|vsim|vcard|vdim|vemb|vinfo|vlinks|vrandmember|vgetattr)",
    "valkey": r"(get|mget|hget|hmget|hkeys|hvals|hexists|hlen|keys|scan|exists|ttl|type|llen|lrange|lindex"
    r"|smembers|sismember|scard|sinter|sunion|sdiff|zrange|zrevrange|zscore|zcard|zcount|zrank|xrange"
    r"|xlen|xread|xinfo|info|ping|dbsize|search|hscan|sscan|zscan|strlen|bitcount|getbit|object)",
    "coredis": r"(get|mget|hget|hgetall|keys|scan|exists|ttl|type|llen|lrange|smembers|zrange|info|ping)",
    "chromadb": r"(get|query|list|count|peek|heartbeat|search)",
    "qdrant_client": r"(get|query|search|scroll|retrieve|count|recommend|discover|collection_exists|info"
    r"|facet|list)",
    "weaviate": r"(get|query|near|bm25|hybrid|fetch|list|exists|aggregate|over_all|iterator|is_|generate)",
    "pymilvus": r"(search|query|get|list|describe|has|hybrid_search|num_entities)",
    "lancedb": r"(search|query|open|list|table_names|count|to_|head|schema)",
    "pinecone": r"(query|fetch|list|describe|search)",
    "neo4j": r"(verify|get_server_info)",
    "neo4j_graphrag": r"(search|get)",
    "falkordb": r"(ro_query|list|explain|profile)",
    "kuzu": r"(get|has)",
    "ladybug": r"(get|has)",
    "gremlin_python": r"(V|E|value|to|next|has)",
    "influxdb_client": r"(query|get|find|ping|health|ready)",
    "couchbase": r"(get|exists|query|search|ping|lookup|scan)",
    "pymemcache": r"(get|gets|stats|version)",
    "kafka": r"(poll|consume|list|describe|get|topics|partitions)",
    "confluent_kafka": r"(poll|consume|list|describe|get)",
    "aiokafka": r"(getone|getmany|list|describe)",
    "pika": r"(basic_get|basic_consume|consume)",
    "surrealdb": r"(select|query|info)",
    "arango": r"(get|find|has|all|query|collections|count)",
    "tinydb": r"(search|get|all|contains|count)",
    "diskcache": r"(get|peek|iterkeys|volume|stats)",
    "ldap3": r"(search|who_am_i)",
    "pysolr": r"(search|more_like|ping)",
    "supabase": r"(select|get|list|download)",
}
DBPURE = re.compile(
    r"(connect|open|close|aclose|cursor|commit|rollback|begin|session|driver|pool|acquire|release|bind"
    r"|register|set_type_codec|dispose|get_database$|get_collection$|get_default_database|limit|sort"
    r"|skip|batch_size|autocommit|options|with_|pipeline|lock|expire_on|sessionmaker|start_session"
    r"|initialize|setup|wait_for|enter|exit|from_url|config$|quit|check_|fetch|as_|to_|register_|get_connection$"
    r"|database$|collections?$|table$|putconn|getconn|wait$|use_|get_bind)"
)

# path of a function that opens or saves a file: (argument, name, read or write, what it returns)
FILELIB = {
    "openpyxl.load_workbook": (0, "filename", "r", "doc"),
    "openpyxl.Workbook": (None, None, "", "doc"),
    "xlrd.open_workbook": (0, "filename", "r", "doc"),
    "xlsxwriter.Workbook": (0, "filename", "w", "doc"),
    "docx.Document": (0, "docx", "r", "doc"),
    "pptx.Presentation": (0, "pptx", "r", "doc"),
    "PIL.Image.open": (0, "fp", "r", "doc"),
    "PIL.Image.new": (None, None, "", "doc"),
    "PIL.Image.fromarray": (None, None, "", "doc"),
    "PIL.ImageFont.truetype": (0, "font", "r", "data"),
    "PIL.ImageGrab.grab": (None, None, "", "doc"),
    "PyPDF2.PdfReader": (0, "stream", "r", "doc"),
    "pypdf.PdfReader": (0, "stream", "r", "doc"),
    "PyPDF2.PdfWriter": (None, None, "", "doc"),
    "pypdf.PdfWriter": (None, None, "", "doc"),
    "PyPDF2.PdfMerger": (None, None, "", "doc"),
    "pdfplumber.open": (0, "path_or_fp", "r", "doc"),
    "fitz.open": (0, "filename", "r", "doc"),
    "fitz.Document": (0, "filename", "r", "doc"),
    "pymupdf.open": (0, "filename", "r", "doc"),
    "pymupdf.Document": (0, "filename", "r", "doc"),
    "pymupdf4llm.to_markdown": (0, "doc", "r", "data"),
    "pdf2image.convert_from_path": (0, "pdf_path", "r", "data"),
    "pdfminer.high_level.extract_text": (0, "pdf_file", "r", "data"),
    "docx2pdf.convert": (0, "input_path", "rw", "data"),
    "docx2txt.process": (0, "docx", "r", "data"),
    "nbformat.read": (0, "fp", "r", "data"),
    "nbformat.write": (1, "fp", "w", "data"),
    "numpy.load": (0, "file", "r", "data"),
    "numpy.loadtxt": (0, "fname", "r", "data"),
    "numpy.save": (0, "file", "w", "data"),
    "numpy.savetxt": (0, "fname", "w", "data"),
    "cv2.imread": (0, "filename", "r", "data"),
    "cv2.imwrite": (0, "filename", "w", "data"),
    "cv2.VideoCapture": (0, "filename", "r", "data"),
    "imageio.imread": (0, "uri", "r", "data"),
    "imageio.imwrite": (0, "uri", "w", "data"),
    "soundfile.info": (0, "file", "r", "data"),
    "soundfile.SoundFile": (0, "file", "m", "doc"),
    "fontTools.ttLib.TTFont": (0, "file", "r", "doc"),
    "fontTools.ttLib.TTCollection": (0, "file", "r", "doc"),
    "librosa.load": (0, "path", "r", "data"),
    "nibabel.load": (0, "filename", "r", "doc"),
    "msoffcrypto.OfficeFile": (0, "file", "r", "doc"),
    "extract_msg.Message": (0, "path", "r", "doc"),
    "openpyxl.reader.excel.load_workbook": (0, "filename", "r", "doc"),
    "docx.opc.package.OpcPackage.open": (0, "pkg_file", "r", "doc"),
    "camelot.read_pdf": (0, "filepath", "r", "doc"),
    "tabula.read_pdf": (0, "input_path", "r", "df"),
    "ezdxf.readfile": (0, "filename", "r", "doc"),
    "trimesh.load": (0, "file_obj", "r", "doc"),
    "yt_dlp.cookies.load_cookies": (0, "file", "r", "data"),
    "soundfile.read": (0, "file", "r", "data"),
    "soundfile.write": (0, "file", "w", "data"),
    "wave.open": (0, "f", "r", "doc"),
    "joblib.load": (0, "filename", "r", "data"),
    "joblib.dump": (1, "filename", "w", "data"),
    "zipfile.ZipFile": (0, "file", "m", "doc"),
    "tarfile.open": (0, "name", "m", "doc"),
    "gzip.open": (0, "filename", "m", "file"),
    "bz2.open": (0, "filename", "m", "file"),
    "lzma.open": (0, "filename", "m", "file"),
    "io.open": (0, "file", "m", "file"),
    "codecs.open": (0, "filename", "m", "file"),
    "aiofiles.open": (0, "file", "m", "file"),
    "anyio.open_file": (0, "file", "m", "file"),
    "h5py.File": (0, "name", "m", "doc"),
    "netCDF4.Dataset": (0, "filename", "m", "doc"),
    "xarray.open_dataset": (0, "filename_or_obj", "r", "doc"),
    "geopandas.read_file": (0, "filename", "r", "df"),
    "rasterio.open": (0, "fp", "m", "doc"),
    "pyarrow.parquet.read_table": (0, "source", "r", "data"),
    "pyarrow.parquet.write_table": (1, "where", "w", "data"),
    "mutagen.File": (0, "filething", "r", "doc"),
    "pydub.AudioSegment.from_file": (0, "file", "r", "doc"),
    "shelve.open": (0, "filename", "w", "doc"),
    "dbm.open": (0, "file", "w", "doc"),
    "linecache.getlines": (0, "filename", "r", "data"),
    "linecache.getline": (0, "filename", "r", "data"),
    "fileinput.input": (0, "files", "r", "data"),
    "tokenize.open": (0, "filename", "r", "file"),
    "xml.etree.ElementTree.parse": (0, "source", "r", "data"),
    "defusedxml.ElementTree.parse": (0, "source", "r", "data"),
    "lxml.etree.parse": (0, "source", "r", "data"),
    "plistlib.load": (None, None, "", "data"),
    "matplotlib.pyplot.savefig": (0, "fname", "w", "data"),
    "matplotlib.pyplot.imread": (0, "fname", "r", "data"),
    "reportlab.pdfgen.canvas.Canvas": (0, "filename", "w", "doc"),
    "reportlab.platypus.SimpleDocTemplate": (0, "filename", "w", "doc"),
    "fpdf.FPDF": (None, None, "", "doc"),
    "graphviz.Digraph": (None, None, "", "doc"),
    "graphviz.Graph": (None, None, "", "doc"),
    "markitdown.MarkItDown": (None, None, "", "doc"),
    "filelock.FileLock": (0, "lock_file", "w", "data"),
    "portalocker.Lock": (0, "filename", "w", "data"),
    "aioshutil.copy": (1, "dst", "w", "data"),
    "send2trash.send2trash": (0, "paths", "w", "data"),
    "magic.from_file": (0, "filename", "r", "data"),
    "exifread.process_file": (None, None, "", "data"),
}
OSREAD = set(W("listdir scandir walk fwalk readlink"))
OSMETA = set(W("stat lstat access"))
OSWRITE = set(
    W("makedirs mkdir remove unlink rmdir removedirs chmod chown utime truncate mkfifo lchmod")
)
OSTWO = set(W("rename replace renames"))
PATHMOD = set(W("exists isfile isdir islink getsize getmtime getctime getatime lexists ismount"))

GAPI_WWW = set(W("drive calendar oauth2 plus"))
GAPI_HOST = {
    "webmasters": "www.googleapis.com",
    "searchconsole": "searchconsole.googleapis.com",
    "people": "people.googleapis.com",
    "customsearch": "customsearch.googleapis.com",
}
AWS_READ = re.compile(r"(get|list|describe|head|download|view)(_|$)")
AWS_PURE = set(
    W(
        "meta exceptions close can_paginate waiter_names generate_presigned_url"
        " generate_presigned_post generate_db_auth_token generate_db_connect_auth_token"
    )
)
