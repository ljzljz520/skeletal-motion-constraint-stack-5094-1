"""儿童剧院的留影翻页机 — audience-facing flipbook over the paper-puppet rig.

At the curtain call the audience flips paper cards by hand to assemble a
group photo of the cast. This module models the cards, the permissions each
family signs, the two products a photograph may leave the theatre in, the
exposure of every face, and the un-shipping (撤片) verdict when a face is
shown past the permission that covers it.

Cards
-----
Four paper cards are flipped from the constrained paper-puppet frames.

* Card 1 is the group card: two children share the single paper_puppet
  joint, so both faces ride on one puppet (front = face_alpha + face_beta).
* Cards 2-4 are the animation run; their fronts carry only face_beta.
* Card 3 has face_alpha printed on its *reverse* (backprint). When the run
  is flipped fast, card 3's reverse overlaps its neighbour's public page,
  so face_alpha — who only agreed to be seen by family — leaks onto the
  public animation.

Products
--------
private album (私册)   The family slow-flips every card. Permission kind
                      ``still``. A reverse page counts, because the family
                      physically holds the cards.
public still (合影)    Card 1 only: the still group photo shown in the lobby.
                      Permission kind ``still``.
public animation (公开动图)
                      Cards 2-4 fast-flipped as a looping clip in the ticket
                      hall. Permission kind ``anim`` (contiguous). Fast
                      flipping makes a reverse insert itself onto the public
                      page; a backprint-only face therefore leaks here.

Permissions
-----------
Every family signs two independent grants *before the handoff* — one for
still photographs and one for the contiguous animation — each scoped to the
audiences that may hold that product. 甲家 only lets face_alpha be seen by
the family. 乙家 lets face_beta be seen both still and animated in the lobby.
Because the two grants are separate, a face may be cleared for the still but
not for the animation (demonstrated by ``permissions_animation_revoked``).

Takedown (撤片)
---------------
A face shown to an audience its permission does not cover is withdrawn. A
card that is an action keyframe cannot be removed (that would cut the
action), so the verdict either (a) reshoots the single backprint-source
card — the site can only reshoot one card — to drop a leaked backprint, or
(b) erases the face from the public page while leaving the animation intact.

Everything renders as HTML/SVG so the same data is checked headless and
shown in the browser.
"""
from __future__ import annotations

import hashlib
import html
import json
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from .camera import Camera
from .evaluator import _pose_json
from .math3d import Quat, Transform, Vec3

FAMILY = "family"
LOBBY = "lobby"
AUDIENCES = (FAMILY, LOBBY)
STILL = "still"
ANIM = "anim"

GROUP_CARD = 1
ANIMATION_CARDS = (2, 3, 4)
BACKPRINT_SOURCE_CARD = 3  # the one card whose reverse leaks face_alpha


# ---------------------------------------------------------------- permissions
@dataclass
class FamilyPermission:
    name: str
    faces: Set[str]
    still_audiences: Set[str] = field(default_factory=set)
    contiguous_audiences: Set[str] = field(default_factory=set)
    signed: bool = True

    def covers(self, face: str, audience: str, kind: str) -> bool:
        if not self.signed or face not in self.faces:
            return False
        allowed = (self.still_audiences if kind == STILL
                   else self.contiguous_audiences)
        return audience in allowed


def default_permissions() -> Dict[str, FamilyPermission]:
    """甲家: face_alpha family only. 乙家: face_beta family + lobby, both kinds."""
    return {
        "甲家": FamilyPermission(
            name="甲家", faces={"face_alpha"},
            still_audiences={FAMILY},
            contiguous_audiences={FAMILY},
        ),
        "乙家": FamilyPermission(
            name="乙家", faces={"face_beta"},
            still_audiences={FAMILY, LOBBY},
            contiguous_audiences={FAMILY, LOBBY},
        ),
    }


def permissions_animation_revoked() -> Dict[str, FamilyPermission]:
    """Variant: 乙家 signs the public *still* but not the public animation.

    Shows that the still and animation grants are independent: face_beta
    stays in the lobby still group photo yet is withdrawn from the lobby
    animation.
    """
    perms = default_permissions()
    perms["乙家"].contiguous_audiences = {FAMILY}
    return perms


def face_permitted(face: str, permissions: Dict[str, FamilyPermission],
                   audience: str, kind: str) -> bool:
    return any(p.covers(face, audience, kind) for p in permissions.values())


# ---------------------------------------------------------------------- cards
@dataclass
class PhotoCard:
    frame_id: int
    faces: List[str]
    backprint_faces: List[str]
    skeleton_worlds: Dict[str, list]
    input_fingerprint: str


FACE_FRONTS = {
    1: ["face_alpha", "face_beta"],  # group card: two children, one puppet
    2: ["face_beta"],
    3: ["face_beta"],
    4: ["face_beta"],
}
FACE_BACKPRINTS = {
    1: [],
    2: [],
    3: ["face_alpha"],  # reverse leaks alpha onto the public animation page
    4: [],
}


def _rotating_card_worlds(app, frame_id: int) -> Dict[str, list]:
    """Constrained frame pose plus a small per-card hand-flip twist on the
    shared puppet joint, so stills differ but remain pieces of one action."""
    app.timeline.apply_frame(frame_id)
    app.evaluate()
    worlds = app.skeleton.world_poses()
    twist = Quat.from_euler(0.0, 0.0, 0.12 * (frame_id - 2))
    puppet = worlds["paper_head"]
    worlds["paper_head"] = Transform(puppet.p, puppet.q * twist)
    return {n: _pose_json(t) for n, t in worlds.items()}


def _fp(worlds: Dict[str, list]) -> str:
    payload = json.dumps(worlds, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def build_cards(app) -> List[PhotoCard]:
    """Cards are built on a state-preserving pass: the flipbook must not
    scramble the editor's current frame or last evaluation."""
    saved_current = app.timeline.current_id
    saved_direction = app.timeline.last_direction
    saved_report = app.last_report
    saved_snaps = app.last_step_snapshots
    saved_inputs = app.last_input_locals
    saved_local = app.skeleton.snapshot()
    cards: List[PhotoCard] = []
    try:
        for fid in app.timeline.frame_ids():
            worlds = _rotating_card_worlds(app, fid)
            cards.append(PhotoCard(
                frame_id=fid,
                faces=list(FACE_FRONTS.get(fid, [])),
                backprint_faces=list(FACE_BACKPRINTS.get(fid, [])),
                skeleton_worlds=worlds,
                input_fingerprint=_fp(worlds),
            ))
    finally:
        app.timeline.current_id = saved_current
        app.timeline.last_direction = saved_direction
        app.last_report = saved_report
        app.last_step_snapshots = saved_snaps
        app.last_input_locals = saved_inputs
        app.skeleton.restore(saved_local)
    return cards


def world_transforms(card: PhotoCard) -> Dict[str, Transform]:
    return {n: Transform(Vec3(*p), Quat(*q))
            for n, (p, q) in card.skeleton_worlds.items()}


# --------------------------------------------------------------------- exposure
@dataclass
class Exposure:
    face: str
    audience: str
    kind: str
    product: str        # private_album | public_still | public_animation
    cards: List[int]    # cards on which the face is visible in this product
    via: str            # front | backprint | mixed


def _faces_on_product(cards: List[PhotoCard], product_cards: List[int],
                      face: str, show_backs: bool,
                      overlap: bool = False) -> tuple:
    """Cards of ``product_cards`` that show ``face`` and how it shows.

    ``show_backs`` admits a face printed on a card's reverse. ``overlap``
    models fast flipping: a reverse inserts onto its *neighbours'* public
    pages, so the face reaches the reverse's card plus one neighbour each side.
    Slow flipping leaves the reverse as its own page, with no overlap.
    """
    fronts, backs = [], []
    for c in cards:
        if c.frame_id not in product_cards:
            continue
        if face in c.faces:
            fronts.append(c.frame_id)
        if show_backs and face in c.backprint_faces:
            backs.append(c.frame_id)
    if overlap and backs:
        spread = set(backs)
        for b in backs:
            spread |= {b - 1, b + 1}
        run = sorted(cid for cid in product_cards if cid in spread)
        if fronts:
            run = sorted(set(run) | set(fronts))
        return run, ("mixed" if fronts else "backprint")
    if backs:
        return sorted(backs), "backprint"
    return sorted(fronts), "front"


def exposures_for(face: str, cards: List[PhotoCard],
                  fast: bool) -> List[Exposure]:
    out: List[Exposure] = []
    all_cards = [c.frame_id for c in cards]

    # private album: the family slow-flips every card, so a reverse page counts.
    fam_still, v1 = _faces_on_product(cards, all_cards, face,
                                      show_backs=True, overlap=False)
    if fam_still:
        out.append(Exposure(face, FAMILY, STILL, "private_album", fam_still, v1))

    # public still group photo: the group card only, fronts only.
    pub_still, v3 = _faces_on_product(cards, [GROUP_CARD], face,
                                      show_backs=False)
    if pub_still:
        out.append(Exposure(face, LOBBY, STILL, "public_still", pub_still, v3))

    # public animation: fast flipping overlaps adjacent reverses onto the
    # public page; slow flipping shows fronts only.
    pub_anim, v4 = _faces_on_product(
        cards, list(ANIMATION_CARDS), face,
        show_backs=fast, overlap=fast)
    if pub_anim:
        out.append(Exposure(face, LOBBY, ANIM, "public_animation", pub_anim, v4))
    return out


# --------------------------------------------------------------------- takedown
_NOTE = {
    "none": "该观众范围内此脸有对应许可，无需撤片。",
    "reshoot_one_card": "背印来源卡是动作关键帧，移去会割断动作；现场只来得及重拍这一张卡，去掉背印即可。",
    "erase_face_public": "此脸在公开页露出且无对应许可；不拆卡以保连贯动作，只在公开页抹去此脸。",
    "erase_face_private": "此脸在私册页露出但无家庭许可；不拆卡，只在私册页抹去此脸。",
}


@dataclass
class Takedown:
    face: str
    audience: str
    kind: str
    product: str
    exposed_cards: List[int]
    permitted: bool
    action: str            # none | reshoot_one_card | erase_face_public | erase_face_private
    touched_cards: List[int]

    def note(self) -> str:
        return _NOTE[self.action]


def takedown_for(exposure: Exposure, permissions: Dict[str, FamilyPermission],
                 cards: List[PhotoCard]) -> Takedown:
    face = exposure.face
    permitted = face_permitted(face, permissions, exposure.audience,
                               exposure.kind)
    if permitted:
        return Takedown(face, exposure.audience, exposure.kind, exposure.product,
                        exposure.cards, True, "none", [])

    if exposure.audience == LOBBY and exposure.via == "backprint":
        # The only uncovered public-animation appearance is a reverse backprint
        # leaking from an adjacent card. That card is an action keyframe, so
        # removing it cuts the action; the site's single allowed reshoot is the
        # fix: reprint that one card without the backprint, run intact.
        source = [cid for cid in exposure.cards
                  if any(c.frame_id == cid and face in c.backprint_faces
                         for c in cards)]
        return Takedown(face, exposure.audience, exposure.kind,
                        exposure.product, exposure.cards, False,
                        "reshoot_one_card", source)

    if exposure.audience == LOBBY:
        return Takedown(face, exposure.audience, exposure.kind,
                        exposure.product, exposure.cards, False,
                        "erase_face_public", list(exposure.cards))

    return Takedown(face, exposure.audience, exposure.kind,
                    exposure.product, exposure.cards, False,
                    "erase_face_private", list(exposure.cards))


# --------------------------------------------------------------------- result
@dataclass
class FlipbookResult:
    cards: List[PhotoCard]
    permissions: Dict[str, FamilyPermission]
    faces: List[str]
    fast: bool
    exposures: List[Exposure]
    takedowns: List[Takedown]

    def _lobby_withdrawn(self, kind: str) -> List[str]:
        return sorted({t.face for t in self.takedowns
                       if t.audience == LOBBY and t.kind == kind
                       and t.action != "none"})

    def _touched_cards(self, audience: str, kind: str) -> List[int]:
        touched: Set[int] = set()
        for t in self.takedowns:
            if t.audience == audience and t.kind == kind and t.action != "none":
                touched |= set(t.touched_cards)
        return sorted(touched)

    def private_album(self) -> dict:
        return {
            "audience": FAMILY,
            "flip": "slow",
            "cards": [c.frame_id for c in self.cards],
            "visible_faces": sorted({f for c in self.cards
                                     for f in (c.faces + c.backprint_faces)
                                     if face_permitted(f, self.permissions,
                                                       FAMILY, STILL)}),
            "withdrawn_faces": sorted({t.face for t in self.takedowns
                                       if t.audience == FAMILY
                                       and t.action != "none"}),
        }

    def public_still(self) -> dict:
        withdrawn = self._lobby_withdrawn(STILL)
        return {
            "audience": LOBBY,
            "flip": "still",
            "cards": [GROUP_CARD],
            "visible_faces": sorted({f for c in self.cards
                                     if c.frame_id == GROUP_CARD
                                     for f in c.faces
                                     if f not in withdrawn}),
            "withdrawn_faces": withdrawn,
            "touched_cards": self._touched_cards(LOBBY, STILL),
        }

    def public_clip(self) -> dict:
        withdrawn = self._lobby_withdrawn(ANIM)
        return {
            "audience": LOBBY,
            "flip": "fast",
            "frames": list(ANIMATION_CARDS),
            "gif_frames": list(ANIMATION_CARDS),
            "visible_faces": sorted({f for c in self.cards
                                     if c.frame_id in ANIMATION_CARDS
                                     for f in c.faces
                                     if f not in withdrawn}),
            "withdrawn_faces": withdrawn,
            "reshot_cards": sorted({cid for t in self.takedowns
                                    if t.audience == LOBBY
                                    and t.kind == ANIM
                                    and t.action == "reshoot_one_card"
                                    for cid in t.touched_cards}),
            "touched_cards": self._touched_cards(LOBBY, ANIM),
        }


def build_flipbook(app, fast: bool = True,
                   permissions: Optional[Dict[str, FamilyPermission]] = None
                   ) -> FlipbookResult:
    cards = build_cards(app)
    permissions = permissions or default_permissions()
    faces = sorted({f for c in cards for f in (c.faces + c.backprint_faces)})
    exposures: List[Exposure] = []
    takedowns: List[Takedown] = []
    for face in faces:
        for exp in exposures_for(face, cards, fast=fast):
            exposures.append(exp)
            takedowns.append(takedown_for(exp, permissions, cards))
    return FlipbookResult(cards=cards, permissions=permissions, faces=faces,
                          fast=fast, exposures=exposures, takedowns=takedowns)


def record_flipbook(app, fast: bool = True) -> dict:
    """Serialisable recording of the two flips: the private album a parent
    flipped open for the family, and the public clip the ticket hall showed.
    """
    return record_result(build_flipbook(app, fast=fast))


def record_result(result: FlipbookResult) -> dict:
    return {
        "faces": result.faces,
        "fast": result.fast,
        "faces_by_card": {
            str(c.frame_id): {"front": c.faces, "back": c.backprint_faces}
            for c in result.cards
        },
        "private_album": result.private_album(),
        "public_still": result.public_still(),
        "public_clip": result.public_clip(),
        "takedowns": [
            {
                "face": t.face,
                "audience": t.audience,
                "kind": t.kind,
                "product": t.product,
                "exposed_cards": t.exposed_cards,
                "permitted": t.permitted,
                "action": t.action,
                "touched_cards": t.touched_cards,
                "note": t.note(),
            }
            for t in result.takedowns
        ],
    }


def card_svgs(app, result: FlipbookResult, width=340, height=260) -> dict:
    """Per-card SVGs for the browser viewer, one for each flip product.

    Faces withdrawn from a product are highlighted (erased) on that product's
    rendering, so the stage shows exactly what the audience is allowed to see.
    """
    private_erased = {t.face for t in result.takedowns
                      if t.audience == FAMILY and t.action != "none"}
    public_erased = {t.face for t in result.takedowns
                     if t.audience == LOBBY and t.action != "none"}
    out = {}
    for card in result.cards:
        faces = set(card.faces) | set(card.backprint_faces)
        out[str(card.frame_id)] = {
            "front": card.faces,
            "back": card.backprint_faces,
            "albums": sorted(faces - private_erased),
            "public_visible": sorted(set(card.faces) - public_erased),
            "svg_album": _card_svg(app, card, width=width, height=height,
                                   erased=private_erased & faces),
            "svg_public": _card_svg(app, card, width=width, height=height,
                                    erased=public_erased & faces),
        }
    return out


# --------------------------------------------------------------------- render
def _card_svg(app, card: PhotoCard, width=240, height=200,
              erased: Set[str] = frozenset()) -> str:
    from .renderer import SvgRenderer

    cam = Camera.from_dict(dict(app.camera.to_dict(), width=width,
                                height=height))
    title = f"卡 {card.frame_id}"
    if erased:
        title += " · 公开页抹去 " + ",".join(sorted(erased))
    return SvgRenderer(cam).render(
        app.skeleton, world_transforms(card),
        active_owner="paper_head" if erased else None,
        title=title,
    )


def render_flipbook_html(app, result: FlipbookResult) -> str:
    pub = result.public_clip()
    still = result.public_still()
    perm_rows = "".join(
        "<tr>"
        f"<td>{html.escape(p.name)}</td>"
        f"<td>{html.escape(', '.join(sorted(p.faces)))}</td>"
        f"<td>{html.escape(', '.join(sorted(p.still_audiences)))}</td>"
        f"<td>{html.escape(', '.join(sorted(p.contiguous_audiences)))}</td>"
        f"<td>{'已签' if p.signed else '未签'}</td>"
        "</tr>"
        for p in result.permissions.values()
    )
    verdict_rows = "".join(
        "<tr>"
        f"<td>{html.escape(t.product)}</td>"
        f"<td>{html.escape(t.face)}</td>"
        f"<td>{'通过' if t.permitted else '撤片'}</td>"
        f"<td class='mono'>{html.escape(str(t.exposed_cards))}</td>"
        f"<td>{html.escape(t.action)}</td>"
        f"<td class='mono'>{html.escape(str(t.touched_cards))}</td>"
        f"<td>{html.escape(t.note())}</td>"
        "</tr>"
        for t in result.takedowns
    )
    cards_html = []
    erased_public = set(still["withdrawn_faces"]) | set(pub["withdrawn_faces"])
    for card in result.cards:
        public_faces = sorted(set(card.faces) - erased_public)
        cards_html.append(
            "<div class='fb-card'>"
            f"<div class='cap'>卡 {card.frame_id}</div>"
            f"{_card_svg(app, card, erased=erased_public & set(card.faces))}"
            f"<div class='cmeta'>正片面孔: {html.escape(', '.join(card.faces) or '—')}</div>"
            f"<div class='cmeta'>背印面孔: {html.escape(', '.join(card.backprint_faces) or '—')}</div>"
            f"<div class='cmeta'>公开页可见: {html.escape(', '.join(public_faces) or '—')}</div>"
            "</div>"
        )
    return (
        "<div class='flipbook'>"
        "<h2>家庭许可（签收前才交到影社）</h2>"
        "<table class='grid'><tr><th>家庭</th><th>面孔</th>"
        "<th>静止合影可见</th><th>连贯动画可见</th><th>状态</th></tr>"
        f"{perm_rows}</table>"
        "<h2>录下的两种翻动</h2>"
        "<table class='grid'><tr><th>产品</th><th>翻法</th><th>纸卡</th>"
        "<th>可见面孔</th><th>撤下/抹去</th></tr>"
        f"<tr><td>私册 private_album</td><td>slow</td>"
        f"<td class='mono'>{html.escape(str(result.private_album()['cards']))}</td>"
        f"<td>{html.escape(', '.join(result.private_album()['visible_faces']))}</td>"
        f"<td>{html.escape(', '.join(result.private_album()['withdrawn_faces']) or '—')}</td></tr>"
        f"<tr><td>公开合影 public_still</td><td>still</td>"
        f"<td class='mono'>{html.escape(str(still['cards']))}</td>"
        f"<td>{html.escape(', '.join(still['visible_faces']))}</td>"
        f"<td>{html.escape(', '.join(still['withdrawn_faces']) or '—')}</td></tr>"
        f"<tr><td>公开动图 public_clip</td><td>fast</td>"
        f"<td class='mono'>{html.escape(str(pub['gif_frames']))}</td>"
        f"<td>{html.escape(', '.join(pub['visible_faces']))}</td>"
        f"<td>{html.escape(', '.join(pub['withdrawn_faces']) or '—')} "
        f"(重拍卡 {html.escape(str(pub['reshot_cards']))})</td></tr></table>"
        "<h2>按露出的面孔给出的撤片结果</h2>"
        "<table class='grid'><tr><th>产品</th><th>面孔</th><th>结论</th>"
        "<th>露出纸卡</th><th>撤片方式</th><th>触及纸卡</th><th>说明</th></tr>"
        f"{verdict_rows}</table>"
        "<h2>纸卡与公开页</h2>"
        "<div class='fb-strip'>" + "".join(cards_html) + "</div>"
        "</div>"
    )
