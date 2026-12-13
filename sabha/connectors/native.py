"""Read-only web search and Jira connectors."""

import base64
import re
from urllib.parse import quote, urlencode, urlsplit

from sabha.agent import STRING, Tool, schema
from sabha.providers.http import request_json


class WebSearch:
    def __init__(self, key, url="https://api.search.brave.com/res/v1/web/search"):
        self.key = key
        self.url = url

    def tools(self):
        return [Tool("search", "Search the public web with a public, non-confidential query.",
                     schema({"query": STRING}, "query"), self.search, delegatable=True)]

    def search(self, _, query):
        querystring = urlencode({"q": query, "count": 5})
        data = request_json(self.url + "?" + querystring,
                            {"X-Subscription-Token": self.key})
        return [{key: item.get(key) for key in ("title", "url", "description")}
                for item in data.get("web", {}).get("results", [])]


class Jira:
    def __init__(self, base_url, email, token):
        parsed = urlsplit(base_url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.path not in ("", "/") or parsed.query or parsed.fragment:
            raise ValueError("JIRA_BASE_URL must be an HTTPS origin")
        self.base_url = base_url.rstrip("/")
        credentials = base64.b64encode(f"{email}:{token}".encode()).decode()
        self.headers = {"Authorization": "Basic " + credentials}

    def tools(self):
        return [
            Tool("issue", "Get a Jira Cloud issue by key.", schema({"key": STRING}, "key"),
                 self.issue, delegatable=True),
            Tool("search", "Search Jira Cloud using JQL. Returns up to 10 issues and a page token.",
                 schema({"jql": STRING, "page_token": STRING}, "jql"), self.search, delegatable=True),
        ]

    def issue(self, _, key):
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*-[0-9]+", key):
            raise ValueError("Invalid Jira issue key")
        url = self.base_url + "/rest/api/3/issue/" + key
        return request_json(url + "?fields=summary,status,assignee,description,updated", self.headers)

    def search(self, _, jql, page_token="", *, fields="summary,status,assignee,updated", limit=10):
        params = {"jql": jql, "maxResults": limit, "fields": fields}
        if page_token:
            params["nextPageToken"] = page_token
        return request_json(self.base_url + "/rest/api/3/search/jql?" + urlencode(params), self.headers)

    def recent_issues(self):
        data = self.search(None, "created >= -14d ORDER BY created DESC", fields="summary,status,created", limit=8)
        return [{"key": issue["key"], "title": issue["fields"]["summary"],
                 "status": issue["fields"]["status"]["name"], "created_at": issue["fields"]["created"],
                 "url": self.base_url + "/browse/" + quote(issue["key"], safe="")}
                for issue in data["issues"]]
