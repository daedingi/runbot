"""Seats: the windows each of a scenario's people works in, and who signs in there.

A scenario is gone through as several people in turn, and a site that lets an
account in once at a time ends one sign-in when the next begins. So a
recording can give each of them a seat: windows with a sign-in of their own,
apart from every other seat's.

The layout's settings say which of a workbook's actors share a seat, and
which registered accounts Runbot signs in with there. An actor the settings
do not name has a seat to themselves, and there a person signs in by hand.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from runbot import accounts, scenario, signin, sites
from runbot.errors import RunbotError

if TYPE_CHECKING:
    from runbot.scenario import Layout, Step
    from runbot.sites import Site

# The seat of a step that says nothing of who does it.
NOBODY = "이름 없음"


@dataclass(frozen=True)
class Seat:
    """The windows one of a scenario's people has to themselves."""

    name: str
    # The workbook's actors who work at it.
    actors: tuple[str, ...]
    # The account Runbot signs in with on a site, by the site's name. On a
    # site that is not here, a person signs in.
    accounts: Mapping[str, str] = field(default_factory=dict)
    # The site its windows open at when Runbot signs in to none there. Empty:
    # the site of the portal its step is done on.
    start_site: str = ""


class Seating:
    """Who sits where: the seat of each actor of a workbook."""

    def __init__(self, seats: Sequence[Seat], notices: Sequence[str] = ()) -> None:
        self._by_name = {seat.name: seat for seat in seats}
        self._by_actor = {actor: seat for seat in seats for actor in seat.actors}
        # What the person has to know about the seats before the run starts.
        self.notices = list(notices)

    def of(self, step: Step) -> Seat:
        """Return the seat a step is done at.

        An actor no seat lists sits at the seat that has their name, and if
        there is none, at one of their own.
        """
        for actor in step.actor:
            if actor in self._by_actor:
                return self._by_actor[actor]
        name = step.actor.first or step.actor.second or NOBODY
        seat = self._by_name.get(name) or Seat(name, (name,))
        self._by_name[name] = self._by_actor[name] = seat
        return seat

    def named(self, name: str) -> Seat | None:
        """Return the seat a person names, by its own name or by an actor's."""
        wanted = " ".join(name.split()).casefold()
        for known in (self._by_name, self._by_actor):
            for told, seat in known.items():
                if told.casefold() == wanted:
                    return seat
        return None

    def among(self, steps: Sequence[Step]) -> list[Seat]:
        """Return the seats the steps are done at, in the order they come up."""
        return list({seat.name: seat for seat in map(self.of, steps)}.values())


def plan(layout: Layout, steps: Sequence[Step], chosen: Sequence[Site]) -> Seating:
    """Work out who sits where when `steps` are gone through on the sites `chosen`.

    `steps` are all the steps of the workbook. Nothing is opened and nobody
    is signed in, so a caller can find out what is wrong with the settings
    before it starts a browser. An account that is registered but may not be
    signed in with right now is left out, and a notice says so: its seat is
    then one where a person signs in.
    """
    if not any(layout.actor):
        raise RunbotError(
            f"양식 설정({scenario.settings_file()})의 columns에 actor가 없어 "
            "사람마다 창을 따로 열 수 없습니다."
        )
    recorded = {site.name for site in chosen}
    known = {actor for step in steps for actor in step.actor if actor}
    notices: list[str] = []
    seats: list[Seat] = []
    for settings in layout.seats:
        signing: dict[str, str] = {}
        for alias in settings.accounts:
            # An account nobody registered is more likely a slip of the hand
            # than a seat meant to be signed in to by hand.
            site = accounts.find(alias).site
            if site not in recorded:
                continue
            if site in signing:
                raise RunbotError(
                    f"창 '{settings.name}': 사이트 '{site}'의 계정이 둘입니다"
                    f"({signing[site]}, {alias}). 한 창은 사이트마다 계정 하나로 "
                    "로그인합니다."
                )
            try:
                signin.site_of(alias)
            except RunbotError as error:
                notices.append(
                    f"창 '{settings.name}': {error} 이 창에서는 직접 로그인하세요."
                )
                continue
            signing[site] = alias
        start_site = settings.start_site
        # A name no site has is a slip of the hand, and said before the start.
        if start_site and sites.find(start_site).name not in recorded:
            notices.append(
                f"창 '{settings.name}': 시작 사이트 '{start_site}'은 이번에 기록하는 "
                "사이트가 아니어서 쓰지 않습니다."
            )
            start_site = ""
        strangers = [actor for actor in settings.actors if actor not in known]
        if strangers:
            notices.append(
                f"창 '{settings.name}'에 적힌 사람 {', '.join(strangers)}: "
                "이 엑셀의 단계에는 없습니다."
            )
        seats.append(Seat(settings.name, settings.actors, signing, start_site))
    seating = Seating(seats, notices)
    # Every actor has a seat from here on, so that a person can name any of them.
    for step in steps:
        seating.of(step)
    return seating
