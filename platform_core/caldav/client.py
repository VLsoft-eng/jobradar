"""CalDAV-клиент (B3) — самописный на httpx: PROPFIND/MKCALENDAR/PUT/REPORT.

Минимум протокола, нужный агенту: создать календарь, записать событие (gated
выше по стеку), прочитать события в окне. Совместим с Яндекс.Календарём
(app-password) и Radicale-стендом; замена провайдера — конфиг (PRD F7.4).
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import httpx

from platform_core.ics import Event, parse_ics

NS = {"D": "DAV:", "C": "urn:ietf:params:xml:ns:caldav"}


class CalDAVError(RuntimeError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"CalDAV {status}: {message}")
        self.status = status


@dataclass(frozen=True)
class CalEvent(Event):
    href: str = ""


class CalDAVClient:
    def __init__(self, http: httpx.Client) -> None:
        self._http = http

    @classmethod
    def connect(cls, base_url: str, username: str = "", password: str = "",
                timeout_s: float = 20.0) -> "CalDAVClient":
        client = httpx.Client(base_url=base_url, timeout=timeout_s,
                              auth=(username, password) if username else None)
        return cls(client)

    # -- запись -------------------------------------------------------------

    def create_calendar(self, calendar_url: str, display_name: str) -> int:
        """MKCALENDAR; 201 создан, 405/409 — уже существует (не ошибка для агента)."""
        body = (
            '<?xml version="1.0"?>'
            '<C:mkcalendar xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:D="DAV:">'
            "<D:set><D:prop><D:resourcetype><D:collection/><C:calendar/></D:resourcetype>"
            f"<D:displayname>{display_name}</D:displayname>"
            "</D:prop></D:set></C:mkcalendar>"
        )
        response = self._http.request("MKCALENDAR", calendar_url, content=body,
                                      headers={"Content-Type": "application/xml"})
        if response.status_code == 201:
            return 201
        if response.status_code in (405, 409):
            return response.status_code  # уже есть
        raise CalDAVError(response.status_code, response.text[:200])

    def put_event(self, calendar_url: str, uid: str, ics_text: str) -> str:
        """PUT события; возвращает href."""
        href = calendar_url.rstrip("/") + f"/{uid}.ics"
        response = self._http.put(href, content=ics_text.encode("utf-8"),
                                  headers={"Content-Type": "text/calendar; charset=utf-8",
                                           "If-None-Match": "*"})
        if response.status_code not in (200, 201, 204):
            raise CalDAVError(response.status_code, response.text[:200])
        return href

    # -- чтение -------------------------------------------------------------

    def query_events(self, calendar_url: str, start: datetime, end: datetime) -> list[CalEvent]:
        """REPORT calendar-query с time-range; возвращает события в окне."""
        stamp = "%Y%m%dT%H%M%SZ"
        body = (
            '<?xml version="1.0"?>'
            '<C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">'
            "<D:prop><D:getetag/><C:calendar-data/></D:prop>"
            "<C:filter><C:comp-filter name=\"VCALENDAR\">"
            '<C:comp-filter name="VEVENT">'
            f'<C:time-range start="{start.astimezone(timezone.utc).strftime(stamp)}"'
            f' end="{end.astimezone(timezone.utc).strftime(stamp)}"/>'
            "</C:comp-filter></C:comp-filter></C:filter>"
            "</C:calendar-query>"
        )
        response = self._http.request("REPORT", calendar_url, content=body,
                                      headers={"Content-Type": "application/xml",
                                               "Depth": "1"})
        if response.status_code != 207:
            raise CalDAVError(response.status_code, response.text[:200])
        return self._parse_multistatus(response.text)

    def _parse_multistatus(self, xml_text: str) -> list[CalEvent]:
        root = ET.fromstring(xml_text)
        events: list[CalEvent] = []
        for response in root.findall("D:response", NS):
            href = response.findtext("D:href", default="", namespaces=NS)
            data = response.findtext("C:propstat/D:prop/C:calendar-data", default="", namespaces=NS)
            if not data:
                # Radicale иногда пишет propstat без namespace-порядка — второй заход
                for prop in response.iter():
                    if prop.tag.endswith("calendar-data") and prop.text:
                        data = prop.text
                        break
            if not data:
                continue
            for event in parse_ics(data):
                events.append(CalEvent(**event.__dict__, href=href))
        return sorted(events, key=lambda e: e.start_ts)
