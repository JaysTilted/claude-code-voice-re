#!/usr/bin/env python3
"""eligibility.py - the steps of the ZDR eligibility check that handle customer names or Anthropic's list.

Run it in your own terminal, from the project's root folder, not in Claude Code. Needs only Python 3.8+.

    eligibility.py get-list [FILE]     download the newest list, or take the file from your account team
    eligibility.py export              run the application's export and keep its result as customers.csv
    eligibility.py match [--by-hand]   match customers.csv against the list and write review.csv
                                       (--by-hand: leave every decision to you, for another matching tool)
    eligibility.py record              open review.csv while you review it, then turn your decisions into results.csv after you type yes
    eligibility.py load [--write]      after you type yes, try results.csv on the application's loader (--write: for real)
    eligibility.py mark [COUNT]        after you type yes, mark the customers you found on the list (or only COUNT of them)
    eligibility.py unmark              after you type moved and yes, remove the marks of customers no longer eligible
    eligibility.py done WHAT           after you type yes, note that you finished terms, workspaces, access or profiles

Its files are in ~/zdr-eligibility-private/. On macOS and Linux, between runs it removes read permission from those
with names (chmod 600 opens one). It also writes the project's
zdr-eligibility/status.txt, which has counts and the next step.
It uses ANTHROPIC_API_KEY (with ANTHROPIC_WORKSPACE_ID) if set, otherwise your ant sign-in, and ANTHROPIC_BASE_URL if set.
It doesn't pass ANTHROPIC_ or CLAUDE_ keys, tokens and headers to the application's commands.

It reads the project's zdr-eligibility/api.json and the commands in zdr-eligibility/plan.json.

names.csv is optional: your own file, where the application lacks these values. Its rows replace the export's:
    customer_id, legal_name, domain (the company's primary domain), confirmed (yes only if the row is one legal
    entity and both values come from your agreement or your own verification; otherwise no)
"""
import sys

if not (sys.flags.isolated or getattr(sys.flags, "safe_path", False)):
    del sys.path[0]  # a file beside this script must not replace a standard module
import collections, csv, datetime, hashlib, http.client, io, json, os, re, secrets, signal, subprocess, time, traceback, unicodedata
import urllib.error, urllib.request
from urllib.parse import urlsplit

API = "https://api.anthropic.com"
DOCS = "https://platform.claude.com/docs/en/manage-claude/user-profiles"
PROJECT = "zdr-eligibility"
PRIVATE = os.path.join(os.path.expanduser("~"), "zdr-eligibility-private")
CUSTOMERS = ["customer_id", "profile_id", "legal_name", "domain", "confirmed"]
RESULTS = ["customer_id", "eligible", "basis", "reference", "decided_on"]
REVIEW = ["row", "decision", "criteria", "why", "customer_id", "legal_name", "domain", "name_on_list", "domain_on_list"]
PERSONAL = set("gmail.com googlemail.com outlook.com hotmail.com live.com msn.com yahoo.com ymail.com icloud.com me.com mac.com "
               "aol.com proton.me protonmail.com pm.me gmx.com gmx.de gmx.net web.de mail.com mail.ru yandex.ru yandex.com "
               "zoho.com fastmail.com hey.com qq.com 163.com 126.com naver.com".split())
FORMS = r"(?: (?:inc|incorporated|llc|llp|lp|ltd|limited|corp|corporation|co|company|plc|gmbh|ag|sa|sas|bv|nv|ab|oy|pty|pte|kk))+$"
BOTH, OTHER_NAME, NAME_ONLY, NONE = "domain and name match", "domain matches but name differs", "only the name matches", "no match"
OWN_TOOL, DROPPED, GONE = "your own match", "no longer on the list", "no longer in your export"
STRAIGHT = {0x2018: "'", 0x2019: "'", 0x201c: '"', 0x201d: '"', 0x2013: "-", 0x2014: "-"}
FINISHED = "checklist step 8, on a new list version or for new customers"
SAID = {"terms": "you accepted the terms for your customers' traffic", "workspaces": "you set up the workspaces as the docs or your account team say",
        "profiles": "your engineer cleared the calls with no profile ID", "access": "your account team gave the go-ahead to offer ZDR"}
HELP = {400: "the version isn't published, your organization has no access to the list, or it's a test organization",
        401: "the credential was refused or lacks the developer scope, so sign in again with the right workspace or check the key",
        403: "your organization doesn't have access to this yet, or the credential lacks the developer role, so ask your account team",
        404: "Anthropic found no such version or profile, so run it again, then ask your account team",
        429: "too many requests, so wait a minute and run it again", 503: "Anthropic was unavailable, so run it again"}
WAIT = time.sleep


def private(name):
    return os.path.join(PRIVATE, name)


def write(path, data):
    """Replaces the file in one step, readable by its owner only."""
    if os.path.lexists(path + ".new"):
        os.remove(path + ".new")
    with open(os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600), "wb") as f:
        f.write(data)
    os.replace(path + ".new", path)


def save(state):
    write(private("state.json"), json.dumps(state).encode())


def read_csv(name, columns=None):
    """Returns the header and rows, however a spreadsheet or shell saved the file."""
    try:
        with open(private(name), "rb") as f:
            raw = f.read()
    except FileNotFoundError:
        sys.exit("%s is missing." % private(name))
    try:
        text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
    except UnicodeDecodeError:
        sys.exit("%s isn't UTF-8. Save it as CSV UTF-8." % name)
    first = text.split("\n", 1)[0]
    lines = list(filter(any, ([cell.strip() for cell in line] for line in csv.reader(
        io.StringIO(text, newline=""), delimiter=max(",;\t", key=first.count)))))
    header = lines[0] if lines else []
    if not header or set(columns or []) - set(header):
        sys.exit("The first line of %s must name its columns%s." % (name, ": " + ",".join(columns) if columns else ""))
    return header, [collections.defaultdict(str, zip(header, line)) for line in lines[1:]]


def csv_bytes(columns, rows, spreadsheet=False):
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\n")
    for row in [dict(zip(columns, columns))] + rows:  # a spreadsheet runs a cell that starts with = + - or @
        writer.writerow([re.sub(r"^(?=[=+@-])", "'", row[c]) if spreadsheet else row[c] for c in columns])
    return out.getvalue().encode("utf-8-sig" if spreadsheet else "utf-8")


def exact(name):
    return " ".join(re.sub(r"[\W_]+", " ", unicodedata.normalize("NFKC", name).casefold().replace(".", "")).split())


def domains(text):
    found = set()
    for one in re.split(r"[\s,;|]+", text.lower()):
        one = re.sub(r"^www\.", "", re.split(r"[/:?#]", re.sub(r"^\w+://", "", one).rsplit("@", 1)[-1])[0]).strip(".")
        try:
            one = one.encode("idna").decode()
        except UnicodeError:
            continue
        if "." in one and one not in PERSONAL:
            found.add(one)
    return found


def an_id(value):
    return isinstance(value, str) and re.fullmatch(r"[\w-]{1,80}", value, re.A) is not None


def ask(text, word):
    if input("%s\nType %s to go on: " % (text, word)).strip().lower() != word:
        sys.exit("Stopped. Nothing was changed.")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Api:
    def __init__(self, state):
        try:
            with open(os.path.join(PROJECT, "api.json"), encoding="utf-8-sig") as f:
                values = json.load(f)
            if not (values["policy"] and values["beta"]):  # the docs have no sample requests
                values["policy"] = input("Policy name of the list, from your account team: ").strip()
                values["beta"] = input("Beta header for the list, from your account team: ").strip()
                if not (an_id(values["policy"]) and an_id(values["beta"])):
                    sys.exit("Those aren't a policy name and a beta header. Ask your account team for the