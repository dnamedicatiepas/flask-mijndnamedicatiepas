import functools
import os
import re
from urllib.parse import quote

from flask import Flask, render_template, request, abort, redirect, url_for, make_response, jsonify, \
    send_from_directory, current_app
from markupsafe import Markup

import pongs
from translation.code import read_translation_table, alleles2tsitnr
from translation.encoding import encode_alleles, decode_alleles
from translation.variants import version_table, lab_table

app = Flask(__name__)

# Temporary while running under /new
from werkzeug.middleware.proxy_fix import ProxyFix
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_prefix=1)

# The data sources of the PONGS procedure (see pongs.py and the README). The
# defaults expect the G-Standaard database in instance/ and the koppelingen and
# locus_definitions repositories next to this one. A config file named by the
# MIJNDNAMEDICATIEPAS_CONF environment variable (an absolute path) overrides them.
_workspace_dir = os.path.dirname(os.path.abspath(__file__))
app.config.from_mapping(
    SQLALCHEMY_DATABASE_URI="sqlite:///" + os.path.join(app.instance_path, "gstandaard.db").replace("\\", "/"),
    TRANSLATION_TABLES_DIR=os.path.join(_workspace_dir, "koppelingen", "vertaling_haplotypes_tsitnrs"),
    LOCUS_DEFINITIONS=os.path.join(_workspace_dir, "locus_definitions", "WES"),
)
app.config.from_envvar("MIJNDNAMEDICATIEPAS_CONF", silent=True)
pongs.db.init_app(app)

# Used for <link rel="canonical"> and og:url, which must be absolute.
# SITE_URL = "https://mijndnamedicatiepas.nl/new"

# The "Voor Patiënten" / "Voor Professionals" toggle in the header. `page` is
# matched against the `current_page` a route passes to mark the active tab.
NAV_TABS = [
    {"page": "patienten", "endpoint": "patienten", "label": "Voor Patiënten"},
    {"page": "professionals", "endpoint": "professionals", "label": "Voor Professionals"},
]

# All FAQ questions, grouped by category. Questions with a "featured" number also
# appear in the short "Veelgestelde Vragen" block (FAQ_ITEMS), at that position.
# Start at 1: 0 counts as not featured.
FAQ_CATEGORIES = [
    {
        "title": "Over de DNAmedicatiepas",
        "items": [
            {"question": "Moet ik betalen voor een pas?", "answer": "De kosten van ca 500 euro worden vergoed door de zorgverzekeraar en belasten het jaarlijkse eigen risico.", "featured": 3},
            {"question": "Lorem Ipsum", "answer": "answer to Lorem Ipsum"}
        ]
    },
    {
        "title": "Pas Aanvragen",
        "items": [
            {"question": "Kan iedereen een medicatiepas krijgen?", "answer": "Op dit moment wordt gewerkt aan het automatiseren van de aanvraag voor de DNAmedicatiepas. Als dit gereed is, zullen nieuwe patienten van de klinische genetica van het Amsterdam UMC en hun ouders, die een uitgebreide DNA-analyse krijgen, standaard worden gevraagd of zij een DNAmedicatiepas willen.", "featured": 1},
            {"question": "Hoe vraag ik een pas aan?", "answer": "U kunt niet zelf een pas aanvragen. De klinisch geneticus biedt u de DNAmedicatiepas aan wanneer een uitgebreide DNA-analyse moet worden uitgevoerd.", "featured": 2},
            {"question": "Lorem Ipsum", "answer": "answer to Lorem Ipsum"}
        ]
    },
    {
        "title": "Privacy & veiligheid",
        "items": [
            {"question": "Is mijn kaart beveiligd?", "answer": "Door middel van een QR-code zijn uw relevante DNA-gegevens op uw DNAmedicatiepas beveiligd. Gegevens die in het informatiesysteem van uw (huis)arts of apotheek worden opgeslagen zijn ook beveiligd.", "featured": 5},
            {"question": "Lorem Ipsum", "answer": "answer to Lorem Ipsum"}
        ]
    },
    {
        "title": "Bij de arts en apotheek",
        "items": [
            {"question": "Wie kan mijn gegevens inzien?", "answer": "De patiënt bepaalt zelf wie toestemming krijgt om de persoonlijke medicatieadviezen in te zien. Op de DNAmedicatiepas wordt niet bijgehouden welke geneesmiddelen worden gebruikt. Dit kan door uw eigen apotheker worden opgevraagd (medicatieoverzicht of medicijnpaspoort).", "featured": 4},
            {"question": "Lorem Ipsum", "answer": "answer to Lorem Ipsum"}
        ]
    }
]

# The "Veelgestelde Vragen" block, shared by the patients, professionals and help
# pages: the featured questions, sorted by their "featured" number.
FAQ_ITEMS = sorted(
    (item for category in FAQ_CATEGORIES for item in category["items"] if item.get("featured")),
    key=lambda item: item["featured"],
)

QR_NAV = [
    {"key": "medicatie", "label": "Medicatie", "endpoint": "medication"},
    {"key": "genoverzicht", "label": "Genoverzicht", "endpoint": "genoverzicht"},
    {"key": "varianten", "label": "Varianten", "endpoint": "varianten"},
]

# The "Mijn Pas" / "Informatie & Contact" toggle in the QR-platform header.
# `page` is matched against `current_page` to mark the active tab. An endpoint
# of None renders the tab without a link (section not built yet).
QR_TABS = [
    {"page": "pas", "endpoint": "medication", "label": "Mijn DNAmedicatiepas"},
    {"page": "help", "endpoint": "help", "label": "Informatie & Contact"},
]

# The issuers for the "Uw resultaat, uitgegeven door:" card on the Mijn Pas
# pages (qr-platform/partials/issuer_card.html), keyed by the lab encoded in
# the pas: the lab_table values in pongs-translation's translation/variants.py.
# A lab without an entry here (e.g. "University of Florida") shows no card.
# The same entries fill the hospital dropdown of the contact card on /app/help/
# (qr-platform/partials/contact_card.html and hospital_contact.html), and the
# hospital logo strips (logo_list in partials/macros.html), in this order.
#   name               Short name, used in the body text, the button label and
#                      the dropdown.
#   logo               Path under static/; a light logo, for dark backgrounds.
#   logo_light         Path under static/; the dark logo, for light backgrounds.
#   logo_alt           Full name, read out instead of the logo; also the
#                      heading of the hospital's contact card.
#   website            The issuer's website, opened from the card's button and
#                      the logo strips.
# Optional, shown on the contact card when set:
#   spokesperson       Contact person.
#   spokesperson_email
#   spokesperson_phone
#   hours              When the contact person can be reached.
#   street, postcode_city  The address.
PLACEHOLDER_HOURS = "Bereikbaar: maandag t/m vrijdag, 9.30 - 15.30 uur"
ISSUERS = {
    "AmsterdamUMC": {
        "name": "Amsterdam UMC",
        "logo": "images/logos/on-dark/amsterdam-umc.svg",
        "logo_light": "images/logos/on-light/amsterdam-umc.svg",
        "logo_alt": "Amsterdam UMC",
        "website": "https://www.amsterdamumc.nl/nl/apotheek/patienteninformatie/mijn-dnamedicatiepas",
        "spokesperson": "Pierre Bet",
        "spokesperson_email": "pm.bet@amsterdamumc.nl",
        "hours": PLACEHOLDER_HOURS,
        "street": "Meibergdreef 9",
        "postcode_city": "1105 AZ, Amsterdam"
    },
    # "Erasmus MC": {
    #     "name": "Erasmus MC",
    #     "logo": "images/logos/on-dark/erasmusmc.svg",
    #     "logo_light": "images/logos/on-light/erasmusmc.svg",
    #     "logo_alt": "Erasmus MC",
    #     "website": "https://www.erasmusmc.nl",
    #     "hours": PLACEHOLDER_HOURS,
    #     "street": "Dr. Molewaterplein 40",
    #     "postcode_city": "3015 GD, Rotterdam"
    # },
    "LUMC": {
        "name": "LUMC",
        "logo": "images/logos/on-dark/lumc.svg",
        "logo_light": "images/logos/on-light/lumc.svg",
        "logo_alt": "Leids Universitair Medisch Centrum",
        "website": "https://www.lumc.nl",
        "spokesperson": "Mark Santcroos",
        "spokesperson_email": "m.a.santcroos@lumc.nl",
        "spokesperson_phone": "+31621436587",
        "hours": PLACEHOLDER_HOURS,
        "street": "Albinusdreef 2",
        "postcode_city": "2333 ZA, Leiden"
    },
    "Maasstad Ziekenhuis": {
        "name": "Maasstad Ziekenhuis",
        "logo": "images/logos/on-dark/maasstad.svg",
        "logo_light": "images/logos/on-light/maasstad.svg",
        "logo_alt": "Maasstad Ziekenhuis",
        "website": "https://www.maasstadziekenhuis.nl",
        "hours": PLACEHOLDER_HOURS,
        "street": "Maasstadweg 21",
        "postcode_city": "3079 DZ, Rotterdam"
    },
    # Not in lab_table yet.
    "Prinses Máxima Centrum": {
        "name": "Prinses Máxima Centrum",
        "logo": "images/logos/on-dark/prinses-maxima.svg",
        "logo_light": "images/logos/on-light/prinses-maxima.svg",
        "logo_alt": "Prinses Máxima Centrum",
        "website": "https://www.prinsesmaximacentrum.nl",
        "hours": PLACEHOLDER_HOURS,
        "street": "Heidelberglaan 25",
        "postcode_city": "3584 CS, Utrecht"
    },
}


def get_issuer(pas):
    return ISSUERS.get(pas["lab"])


# The "Uw Adviezen" list on the Medicatie page
# (qr-platform/pages/mijn-pas/medicatie.html), one row per advice in the pas's
# report (see pongs.get_pas()):
#   name         Medication name, the row's title.
#   summary      One-line reason shown under the name.
#   phenotype    The tag on the row; the filter chips are built from these.
#   explanation  Shown when the row is opened.
#   advice       The text in the "Advies" box under the explanation.
# The G-Standaard advice text is HTML: an explanation paragraph followed by the
# advice (usually a list). It is split into explanation and advice when it has
# that shape, else it is all advice.
ADVICE_TEXT = re.compile(r"\s*<p>(?P<explanation>.*?)</p>(?P<advice>.*)", re.DOTALL)


def get_medications(pas):
    medications = []
    for entry in pas["report"]:
        explanation, advice = "", entry["action"]
        match = ADVICE_TEXT.fullmatch(entry["action"])
        if match and match["advice"].strip():
            explanation, advice = match["explanation"], match["advice"]

        medications.append({
            "name": entry["protocol"][:1].upper() + entry["protocol"][1:],
            "summary": entry["pad"],
            "phenotype": entry["phenotype"] or entry["gene"],
            # The G-Standaard text is trusted licensed data; pongs-flask shows it with |safe too.
            "explanation": Markup(explanation),
            "advice": Markup(advice),
        })
    return medications


# Every Mijn Pas page needs the pas, and the SPA navigation loads them one by
# one, so the result of the procedure (~1 s) is kept per profile.
@functools.lru_cache(maxsize=256)
def _get_pas(scheme, encoded_profile):
    return pongs.get_pas(scheme, encoded_profile)


def load_pas(scheme, encoded_profile):
    try:
        return _get_pas(scheme, encoded_profile)
    except Exception:
        abort(404)


# checks if the X-Requested-With is given in the fetch
# If it is, only the inner page fragment gets returned.
# If not, the return will also include the outer template/shell in the response
# `current_page` picks the active header tab (see QR_TABS).
# The same URL answers with a fragment or a full page depending on that header,
# so the response says so (Vary) for the browser's and the service worker's caches.
# `page_title` (optional) is the first part of the <title>. A fragment carries
# the full title in the X-Page-Title header (percent-encoded: headers are
# Latin-1), so spa.js can update document.title after a swap (WCAG 2.4.2).
def render_page(template, active_nav, current_page="pas", page_title=None, **context):
    document_title = f"{page_title} – DNAmedicatiepas" if page_title else "DNAmedicatiepas"
    context.update(nav=QR_NAV, active=active_nav, current_page=current_page,
                   page_title=page_title, document_title=document_title)
    if request.headers.get("X-Requested-With") == "fetch":
        response = make_response(render_template(template, **context))
        response.headers["X-Page-Title"] = quote(document_title)
        # spa.js only swaps responses marked as fragments; anything else (a
        # full page, an error page) it loads as a normal navigation instead.
        response.headers["X-Fragment"] = "1"
    else:
        response = make_response(render_template("qr-platform/template.html", inner_template=template, **context))
    response.vary.add("X-Requested-With")
    return response


# A Mijn Pas page: qr-platform/pages/mijn-pas/<page>.html, whose nav key is also
# <page>. Each of these pages includes the issuer card, so `issuer` is passed on
# full and AJAX loads alike. `issuer_key` (its ISSUERS key, or None) goes into
# body[data-issuer-key], so the contact card on /app/help/ can show this pas's
# issuer (see pwa.js and contact-card.js). Extra keyword arguments are passed
# to the page.
# The title names the tab, e.g. "Genoverzicht – Mijn Pas – DNAmedicatiepas",
# so each page has its own (WCAG 2.4.2).
def render_mijn_pas(page, encoded_profile, pas, **context):
    label = next(item["label"] for item in QR_NAV if item["key"] == page)
    return render_page(f"qr-platform/pages/mijn-pas/{page}.html", page,
                       page_title=f"{label} – Mijn Pas",
                       encoded_profile=encoded_profile, issuer=get_issuer(pas),
                       issuer_key=pas["lab"] if pas["lab"] in ISSUERS else None, **context)


@app.context_processor
def inject_globals():
    return {"site_url": request.root_url, "nav_tabs": NAV_TABS, "faq_items": FAQ_ITEMS, "qr_tabs": QR_TABS,
            "issuers": ISSUERS}


# The Mijn Pas pages take the profile's scheme (v1 or v2) from the URL. Links
# between them keep the scheme of the current page, so templates only pass
# encoded_profile to url_for().
@app.url_defaults
def add_scheme(endpoint, values):
    if "scheme" in values or not request.view_args or "scheme" not in request.view_args:
        return
    if app.url_map.is_endpoint_expecting(endpoint, "scheme"):
        values["scheme"] = request.view_args["scheme"]


@app.route("/")
def patienten():
    return render_template("pages/patienten.html", current_page="patienten")


@app.route("/voor-professionals/")
def professionals():
    return render_template("pages/professionals.html", current_page="professionals")


# The full FAQ page: every category in FAQ_CATEGORIES plus the contact card.
# To move it, change only this path: every link to it uses url_for("faq").
# `info_href` makes the header's and footer's "Informatie aanvragen" scroll to
# the contact card on this page instead of opening /app/help/.
@app.route("/faq/")
def faq():
    return render_template("pages/faq.html", current_page="patienten", faq_categories=FAQ_CATEGORIES,
                           hospitals=ISSUERS)


# here starts the app routing for the qr platform
# <scheme> is how the profile is encoded: v1 (variants) or v2 (alleles), see pongs.py.
@app.route('/app/<any(v1, v2):scheme>/<encoded_profile>/')
def medication(scheme, encoded_profile):
    pas = load_pas(scheme, encoded_profile)
    return render_mijn_pas("medicatie", encoded_profile, pas, medications=get_medications(pas))


@app.route('/app/<any(v1, v2):scheme>/<encoded_profile>/genoverzicht/')
def genoverzicht(scheme, encoded_profile):
    pas = load_pas(scheme, encoded_profile)
    return render_mijn_pas("genoverzicht", encoded_profile, pas, genes=pas["genes"])


@app.route('/app/<any(v1, v2):scheme>/<encoded_profile>/varianten/')
def varianten(scheme, encoded_profile):
    pas = load_pas(scheme, encoded_profile)
    return render_mijn_pas("varianten", encoded_profile, pas, variants=pas["variants"])

# The "Informatie & Contact" tab: not tied to a pas, so the shell is rendered
# without encoded_profile (no pill nav, manifest or data-pas-url).
# `selected_key` preselects a hospital in the contact card (see help_contact).
def render_help(selected_key=None):
    return render_page("qr-platform/pages/help.html", "help", current_page="help",
                       page_title="Informatie & Contact", site_footer=True,
                       hospitals=ISSUERS, selected_key=selected_key)


@app.route('/app/help/')
def help():
    return render_help()


# One hospital's contact details for the contact card on /app/help/. Its
# dropdown fetches this with X-Requested-With: fetch (via spa.js) and swaps the
# fragment into the card. A normal load (a shared link, or a failed fetch, which
# spa.js retries as a full load) gets the whole help page with that hospital
# already selected.
@app.route('/app/help/contact/<issuer_key>/')
def help_contact(issuer_key):
    if issuer_key not in ISSUERS:
        abort(404)
    if request.headers.get("X-Requested-With") != "fetch":
        return render_help(issuer_key)
    response = make_response(render_template("qr-platform/partials/hospital_contact.html",
                                             hospital=ISSUERS[issuer_key]))
    response.vary.add("X-Requested-With")
    return response


# ===== PWA (installable, offline Mijn Pas) =====
# The Mijn Pas pages are a Progressive Web App: static/script/sw.js keeps the
# pages a patient has seen so they open offline, and static/script/pwa.js
# registers it and shows the install and offline banners. The encoded profile
# is never decoded in the browser: the server writes the pas's URL into the
# page (data-pas-url) and the client only stores and reloads whole URLs.

# One manifest per pas: its start_url is the pas's Medicatie page, so an app
# installed from a pas always opens that pas, also on iOS where a home-screen
# app does not share storage with Safari. The id is the start_url too, so
# several passes can be installed side by side.
@app.route('/app/<any(v1, v2):scheme>/<encoded_profile>/manifest.webmanifest')
def manifest(scheme, encoded_profile):
    load_pas(scheme, encoded_profile)  # 404 for a profile that doesn't decode
    start_url = url_for("medication", encoded_profile=encoded_profile)

    def icon(filename, size, purpose="any"):
        return {"src": url_for("static", filename=f"images/pwa/{filename}"),
                "sizes": f"{size}x{size}", "type": "image/png", "purpose": purpose}

    response = jsonify({
        "id": start_url,
        "start_url": start_url,
        "scope": url_for("app_launcher"),
        "name": "DNAmedicatiepas",
        "short_name": "Mijn Pas",
        "description": "Uw persoonlijke medicatieadviezen op basis van uw DNA, ook zonder internet.",
        "lang": "nl",
        "dir": "ltr",
        "display": "standalone",
        "background_color": "#FBF9FA",
        "theme_color": "#FBF9FA",
        "icons": [
            icon("icon-192.png", 192),
            icon("icon-512.png", 512),
            icon("icon-maskable-512.png", 512, "maskable"),
        ],
    })
    response.mimetype = "application/manifest+json"
    return response


# Served from /app/ rather than /static/ so its scope is /app/ (a service
# worker controls only the paths under its own URL). no-cache: the browser
# must check for a new version on every registration.
@app.route('/app/sw.js')
def service_worker():
    response = send_from_directory(os.path.join(app.static_folder, "script"), "sw.js",
                                   mimetype="application/javascript", max_age=0)
    response.headers["Cache-Control"] = "no-cache"
    return response


# The fallback start page: opens the pas last viewed on this device (stored by
# pwa.js), or asks to scan the QR code. sw.js precaches it.
@app.route('/app/')
def app_launcher():
    return render_template("qr-platform/pages/launcher.html")


# What sw.js shows for a page that was never opened while online.
@app.route('/app/offline/')
def app_offline():
    return render_template("qr-platform/pages/offline.html")


# The QR codes on issued passes point to pongs-flask's /v1/<profile> and
# /v2/<profile>; they open the pas here.
@app.route('/<any(v1, v2):scheme>/<encoded_profile>/')
def pongs_profile(scheme, encoded_profile):
    return redirect(url_for("medication", scheme=scheme, encoded_profile=encoded_profile))

@app.route('/v2/generator/url')
def generate_url():
    version = request.args.get('version')
    assert version in version_table.values()
    lab = request.args.get('lab')
    assert lab in lab_table.values()
    genes = [tuple(gene.split(',')) for gene in request.args.getlist('gene')]

    translation_table = read_translation_table(
        os.path.join(current_app.config['TRANSLATION_TABLES_DIR'], version + ".yaml"))

    alleles = []
    for gene in genes:
        name, allele_a, allele_b = gene
        hap = {"gene": name, "allele_a": allele_a, "allele_b": allele_b}
        for index in range(len(translation_table)):
            if translation_table[index] == translation_table[index] | hap:
                alleles.append(index)
                break

    size = len(translation_table)
    enc = encode_alleles(alleles, version, lab, size)

    response = make_response(f"{request.url_root}v2/{enc.decode()}")
    response.mimetype = "text/plain"
    return response



@app.errorhandler(404)
def not_found(e):
    # No current_page: neither nav tab is the page being shown.
    # QR-platform URLs get the 404 inside the QR shell (or as a fragment for
    # spa.js). "/app/", not "/app": that would also catch /apple-touch-icon.png.
    if request.path.startswith("/app/"):
        response = render_page("qr-platform/pages/404.html", None,
                               current_page=None, page_title="Pagina niet gevonden")
        response.status_code = 404
        return response
    return render_template("pages/404.html"), 404


if __name__ == "__main__":
    app.run(debug=True)
