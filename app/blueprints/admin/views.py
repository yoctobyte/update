import functools
from datetime import datetime, timezone

from flask import (
    render_template, request, redirect, url_for,
    session, flash, abort, current_app
)

from . import bp
from ...extensions import db, limiter
from ...models import (
    Source, ExtractionRule, Story, StoryMergeLog,
    Article, Topic, Event, RedactieEvent, SuggestedTopic, SiteSetting, RedactionalPost
)
from ...services import clustering, extractor, llm


# Required rule purposes per source type
_REQUIRED_PURPOSES = {
    "link_page":    {"links", "content"},
    "article_page": {"content"},
    "rss":          set(),
    "agenda":       {"events"},
}


# ── Auth ──────────────────────────────────────────────────────────────────────

def login_required(f):
    @functools.wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("admin_logged_in"):
            return redirect(url_for("admin.login"))
        return f(*args, **kwargs)
    return decorated


@bp.route("/login", methods=["GET", "POST"])
@limiter.limit("10 per minute; 30 per hour")
def login():
    if request.method == "POST":
        import bcrypt
        pw = request.form.get("password", "").encode()
        stored_hash = current_app.config.get("ADMIN_PASSWORD_HASH", "").encode()
        if not stored_hash:
            flash("Beheerderswachtwoord niet geconfigureerd. Voer ./changepassword.sh uit.", "error")
        elif bcrypt.checkpw(pw, stored_hash):
            session["admin_logged_in"] = True
            return redirect(url_for("admin.dashboard"))
        else:
            flash("Onjuist wachtwoord.", "error")
    return render_template("admin/login.html")


@bp.route("/logout")
def logout():
    session.pop("admin_logged_in", None)
    return redirect(url_for("main.index"))


# ── Dashboard / Warnings ──────────────────────────────────────────────────────

@bp.route("/")
@login_required
def dashboard():
    failing_sources = Source.query.filter(Source.consecutive_failures > 0).all()
    pending_rules = ExtractionRule.query.filter_by(approved=False).filter(
        ExtractionRule.rule_definition != ""
    ).all()
    pending_merges = StoryMergeLog.query.filter_by(outcome="pending").count()
    article_count = Article.query.count()
    story_count = Story.query.filter_by(status="active").count()
    pending_topics = SuggestedTopic.query.filter_by(status="pending").count()

    return render_template(
        "admin/dashboard.html",
        failing_sources=failing_sources,
        pending_rules=pending_rules,
        pending_merges=pending_merges,
        article_count=article_count,
        story_count=story_count,
        pending_topics=pending_topics,
    )


# ── Sources ───────────────────────────────────────────────────────────────────

@bp.route("/bronnen")
@login_required
def sources():
    all_sources = Source.query.order_by(Source.name).all()
    article_counts = {s.id: s.articles.count() for s in all_sources}
    return render_template("admin/sources.html", sources=all_sources, article_counts=article_counts)


def _normalize_source_url(raw: str) -> str:
    """Prepend https:// if no protocol given."""
    raw = raw.strip()
    if raw and "://" not in raw:
        raw = "https://" + raw
    return raw


def _validate_source_url(url: str) -> str | None:
    """Return error string if URL is not safe to scrape, else None."""
    import ipaddress
    from urllib.parse import urlparse
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return "Alleen http:// en https:// URLs zijn toegestaan."
    host = parsed.hostname or ""
    # Block IP literals pointing to private/loopback ranges
    try:
        addr = ipaddress.ip_address(host)
        if addr.is_private or addr.is_loopback or addr.is_link_local:
            return "Interne IP-adressen zijn niet toegestaan als bron."
    except ValueError:
        pass  # hostname, not an IP literal — fine
    return None


@bp.route("/bronnen/nieuw", methods=["GET", "POST"])
@login_required
def source_new():
    if request.method == "POST":
        raw_url = request.form.get("url", "").strip()
        url = _normalize_source_url(raw_url)
        err = _validate_source_url(url)
        if err:
            flash(err, "error")
            return render_template("admin/source_form.html", source=None)
        name = request.form.get("name", "").strip() or raw_url
        src_type = request.form.get("type", "link_page")  # 'rss' | 'link_page' | 'article_page' | 'agenda'

        source = Source(
            name=name,
            base_url=url,
            type=src_type,
            search_depth=int(request.form.get("search_depth", 1)),
            filter_scope=request.form.get("filter_scope", "none"),
            trusted_local=bool(request.form.get("trusted_local")),
            render_js=bool(request.form.get("render_js")),
            cookie_accept_selector=request.form.get("cookie_accept_selector", "").strip() or None,
            active=False,
        )
        db.session.add(source)
        db.session.flush()  # get source.id before commit

        _create_initial_rules(source)
        db.session.commit()
        flash(f"Bron '{source.name}' toegevoegd — controleer en genereer de extractieregel.", "info")
        return redirect(url_for("admin.rules"))
    return render_template("admin/source_form.html", source=None)


@bp.route("/bronnen/<int:source_id>/bewerk", methods=["GET", "POST"])
@login_required
def source_edit(source_id):
    source = Source.query.get_or_404(source_id)
    if request.method == "POST":
        raw_url = request.form.get("url", "").strip()
        url = _normalize_source_url(raw_url)
        err = _validate_source_url(url)
        if err:
            flash(err, "error")
            return render_template("admin/source_form.html", source=source)
        source.name = request.form.get("name", "").strip() or raw_url
        source.base_url = url
        source.type = request.form.get("type", "link_page")
        source.search_depth = int(request.form.get("search_depth", 1))
        source.filter_scope = request.form.get("filter_scope", "none")
        source.trusted_local = bool(request.form.get("trusted_local"))
        source.render_js = bool(request.form.get("render_js"))
        source.cookie_accept_selector = request.form.get("cookie_accept_selector", "").strip() or None
        db.session.commit()
        flash("Bron opgeslagen.", "success")
        return redirect(url_for("admin.sources"))
    return render_template("admin/source_form.html", source=source)


@bp.route("/bronnen/<int:source_id>/toggle", methods=["POST"])
@login_required
def source_toggle(source_id):
    source = Source.query.get_or_404(source_id)
    source.active = not source.active
    db.session.commit()
    return render_template("admin/partials/source_row.html", source=source,
                           article_counts={source.id: source.articles.count()})


@bp.route("/bronnen/<int:source_id>/verwijder", methods=["POST"])
@login_required
def source_delete(source_id):
    source = Source.query.get_or_404(source_id)
    db.session.delete(source)
    db.session.commit()
    flash(f"Bron '{source.name}' verwijderd.", "info")
    return redirect(url_for("admin.sources"))


@bp.route("/bronnen/<int:source_id>/ophalen", methods=["POST"])
@login_required
def source_fetch_now(source_id):
    from ...services.fetcher import fetch_source
    from ...services.extractor import extract_all_pending
    source = Source.query.get_or_404(source_id)
    new_count = fetch_source(source)
    extract_all_pending(current_app._get_current_object())
    flash(f"Opgehaald: {new_count} nieuwe item(s) voor '{source.name}'.", "info")
    return redirect(url_for("admin.sources"))


# ── Extraction Rules ──────────────────────────────────────────────────────────

@bp.route("/regels")
@login_required
def rules():
    pending = ExtractionRule.query.filter_by(approved=False)\
        .order_by(ExtractionRule.created_at.desc()).all()

    # Sources missing rules they should have based on their type
    all_rules = ExtractionRule.query.all()
    covered = {}  # source_id -> set of purposes covered (pending or approved)
    for r in all_rules:
        covered.setdefault(r.source_id, set()).add(r.rule_purpose)

    unconfigured = []
    for source in Source.query.all():
        required = _REQUIRED_PURPOSES.get(source.type, set())
        purposes = covered.get(source.id, set())
        if not required.issubset(purposes):
            unconfigured.append(source)

    approved = ExtractionRule.query.filter_by(approved=True)\
        .order_by(ExtractionRule.source_id, ExtractionRule.rule_purpose, ExtractionRule.created_at.asc()).all()

    return render_template("admin/rules.html", pending_rules=pending, approved_rules=approved, unconfigured_sources=unconfigured)


@bp.route("/bronnen/<int:source_id>/init-regels", methods=["POST"])
@login_required
def source_init_rules(source_id):
    """Create blank pending extraction rules for any purpose the source is missing."""
    source = Source.query.get_or_404(source_id)
    existing_purposes = {
        r.rule_purpose for r in ExtractionRule.query.filter_by(source_id=source.id).all()
    }
    required = _REQUIRED_PURPOSES.get(source.type, set())
    for purpose in required - existing_purposes:
        db.session.add(ExtractionRule(
            source_id=source.id, rule_type="css_selector", rule_definition="",
            approved=False, scope="persistent", rule_purpose=purpose,
        ))
    db.session.commit()
    flash(f"Regels aangemaakt voor '{source.name}' — genereer ze hieronder.", "info")
    return redirect(url_for("admin.rules"))


@bp.route("/bronnen/<int:source_id>/extra-regel/<purpose>", methods=["POST"])
@login_required
def source_add_rule(source_id, purpose):
    """Add an extra blank rule for the same purpose (e.g. a second links selector)."""
    source = Source.query.get_or_404(source_id)
    if purpose not in ("links", "content", "events"):
        abort(400)
    db.session.add(ExtractionRule(
        source_id=source.id, rule_type="css_selector", rule_definition="",
        approved=False, scope="persistent", rule_purpose=purpose,
    ))
    db.session.commit()
    flash(f"Extra {purpose}regel aangemaakt voor '{source.name}'.", "info")
    return redirect(url_for("admin.rules"))


@bp.route("/regels/<int:rule_id>/voorbeeld")
@login_required
def rule_preview(rule_id):
    rule = ExtractionRule.query.get_or_404(rule_id)
    source = rule.source
    preview_text = None
    preview_links = None
    preview_events_count = None
    combined_links = None
    sample_url_used = None

    if rule.rule_definition:
        if rule.rule_purpose == "links":
            html = extractor.get_listing_html(source)
            if html:
                preview_links = extractor.apply_links_rule(rule, html, source.base_url)
                # Also show what all approved rules together would yield
                other_approved = ExtractionRule.query.filter(
                    ExtractionRule.source_id == source.id,
                    ExtractionRule.rule_purpose == "links",
                    ExtractionRule.approved == True,
                    ExtractionRule.id != rule.id,
                ).all()
                if other_approved:
                    seen = set(preview_links or [])
                    combined_links = list(preview_links or [])
                    for r in other_approved:
                        for u in extractor.apply_links_rule(r, html, source.base_url):
                            if u not in seen:
                                seen.add(u)
                                combined_links.append(u)
        elif rule.rule_purpose == "events":
            html = extractor.get_listing_html(source)
            if html:
                elements = extractor.apply_events_rule(rule, html)
                preview_events_count = len(elements)
        else:
            # content: use ?sample_url= if provided, else auto-select
            sample_url_used = request.args.get("sample_url", "").strip() or None
            if sample_url_used:
                html = extractor._fetch_html(sample_url_used, source)
                if not html:
                    flash(f"Kon de opgegeven URL niet ophalen: {sample_url_used}", "error")
                    sample_url_used = None
                    html = extractor.get_article_sample_html(source)
            else:
                html = extractor.get_article_sample_html(source)
            if html:
                preview_text = extractor.apply_content_rule(rule, html)

    return render_template(
        "admin/rule_preview.html",
        rule=rule,
        source=source,
        preview_text=preview_text,
        preview_links=preview_links,
        combined_links=combined_links,
        preview_events_count=preview_events_count,
        sample_url_used=sample_url_used,
    )


@bp.route("/regels/<int:rule_id>/keur-goed", methods=["POST"])
@login_required
def rule_approve(rule_id):
    rule = ExtractionRule.query.get_or_404(rule_id)
    rule.approved = True
    rule.scope = request.form.get("scope", "persistent")
    db.session.commit()
    # HTMX request from rule_row: return empty string so the row is removed from the pending list
    if request.headers.get("HX-Request"):
        return ""
    # Regular POST from rule_preview page: redirect back to rules
    flash(f"Regel goedgekeurd voor '{rule.source.name}'.", "success")
    return redirect(url_for("admin.rules"))


@bp.route("/regels/<int:rule_id>/verwijder", methods=["POST"])
@login_required
def rule_delete(rule_id):
    rule = ExtractionRule.query.get_or_404(rule_id)
    source_name = rule.source.name
    db.session.delete(rule)
    db.session.commit()
    # HTMX request from rule_row: return empty string so the row disappears
    if request.headers.get("HX-Request"):
        return ""
    flash(f"Regel verwijderd voor '{source_name}'.", "info")
    return redirect(url_for("admin.rules"))


@bp.route("/bronnen/<int:source_id>/genereer-nieuw/<purpose>", methods=["POST"])
@login_required
def rule_generate_new(source_id, purpose):
    """Generate a brand-new pending rule for an approved source+purpose — never touch the live rule."""
    source = Source.query.get_or_404(source_id)
    if purpose not in ("links", "content", "events"):
        abort(400)
    new_rule = ExtractionRule(
        source_id=source.id, rule_type="css_selector", rule_definition="",
        approved=False, scope="persistent", rule_purpose=purpose,
    )
    db.session.add(new_rule)
    db.session.flush()
    # Redirect to the new rule's generate endpoint (which will do the actual AI call)
    return redirect(url_for("admin.rule_generate", rule_id=new_rule.id),
                    code=307)  # 307 preserves POST method + body (sample_url)


@bp.route("/regels/<int:rule_id>/genereer", methods=["POST"])
@login_required
def rule_generate(rule_id):
    rule = ExtractionRule.query.get_or_404(rule_id)
    source = rule.source

    # Safety: never overwrite an approved rule — the UI should route via rule_generate_new instead
    if rule.approved:
        flash("Kan een goedgekeurde regel niet overschrijven. Gebruik '+ Nieuwe variant genereren'.", "error")
        return redirect(url_for("admin.rule_preview", rule_id=rule.id))

    if rule.rule_purpose == "links":
        html_sample = extractor.get_listing_html(source)
        sample_url_used = source.base_url
        if not html_sample:
            flash("Kon de lijstpagina niet ophalen.", "error")
            return redirect(url_for("admin.rule_preview", rule_id=rule.id))
    elif rule.rule_purpose == "events":
        html_sample = extractor.get_listing_html(source)
        sample_url_used = source.base_url
        if not html_sample:
            flash("Kon de agendapagina niet ophalen.", "error")
            return redirect(url_for("admin.rule_preview", rule_id=rule.id))
    else:
        # For content rules: admin may supply a concrete article URL to use as sample
        sample_url_used = request.form.get("sample_url", "").strip()
        if sample_url_used:
            if "://" not in sample_url_used:
                sample_url_used = "https://" + sample_url_used
            html_sample = extractor._fetch_html(sample_url_used, source)
            if not html_sample:
                flash(f"Kon de opgegeven URL niet ophalen: {sample_url_used}", "error")
                return redirect(url_for("admin.rule_preview", rule_id=rule.id))
        else:
            html_sample = extractor.get_article_sample_html(source)
            sample_url_used = None
        if not html_sample:
            flash(
                "Geen artikelpagina beschikbaar als voorbeeld. "
                "Vul een artikel-URL in het veld hieronder in, of keur eerst de linkregel goed.",
                "error",
            )
            return redirect(url_for("admin.rule_preview", rule_id=rule.id))

    # Collect existing rule definitions for this source+purpose so the AI avoids duplicating them
    existing_definitions = [
        r.rule_definition for r in ExtractionRule.query.filter(
            ExtractionRule.source_id == source.id,
            ExtractionRule.rule_purpose == rule.rule_purpose,
            ExtractionRule.id != rule.id,
            ExtractionRule.rule_definition != "",
        ).all()
    ]

    # Truncate for the LLM — full HTML can be 100 KB+; 15 000 chars is plenty for structure analysis
    LLM_HTML_LIMIT = 15_000
    result = llm.generate_extraction_rule(
        sample_url_used or source.base_url, html_sample[:LLM_HTML_LIMIT],
        purpose=rule.rule_purpose,
        existing_rules=existing_definitions,
    )
    if result:
        rule.rule_type = result["rule_type"]
        rule.rule_definition = result["rule_definition"]
        db.session.commit()
        flash("Regel gegenereerd — controleer het voorbeeld.", "info")
    else:
        flash("AI kon geen regel genereren.", "error")
    return redirect(url_for("admin.rule_preview", rule_id=rule.id,
                            sample_url=sample_url_used or ""))


# ── Story merge queue ─────────────────────────────────────────────────────────

@bp.route("/samenvoegen")
@login_required
def merge_queue():
    page = request.args.get("page", 1, type=int)
    pagination = (
        StoryMergeLog.query
        .filter_by(outcome="pending")
        .order_by(StoryMergeLog.created_at.desc())
        .paginate(page=page, per_page=20, error_out=False)
    )
    return render_template("admin/merge_queue.html", pagination=pagination)


@bp.route("/samenvoegen/log")
@login_required
def merge_log():
    page = request.args.get("page", 1, type=int)
    pagination = (
        StoryMergeLog.query
        .order_by(StoryMergeLog.created_at.desc())
        .paginate(page=page, per_page=50, error_out=False)
    )
    return render_template("admin/merge_log.html", pagination=pagination)


@bp.route("/samenvoegen/<int:log_id>/accepteer", methods=["POST"])
@login_required
def merge_accept(log_id):
    log = StoryMergeLog.query.get_or_404(log_id)
    article = log.article
    story = log.story
    if story not in article.stories:
        article.stories.append(story)
    log.outcome = "merged"
    log.resolved_by = "admin"
    log.resolved_at = datetime.now(timezone.utc)
    db.session.commit()
    return render_template("admin/partials/merge_item.html", log=log)


@bp.route("/samenvoegen/<int:log_id>/weiger", methods=["POST"])
@login_required
def merge_reject(log_id):
    log = StoryMergeLog.query.get_or_404(log_id)
    log.outcome = "rejected"
    log.resolved_by = "admin"
    log.resolved_at = datetime.now(timezone.utc)
    db.session.commit()
    return render_template("admin/partials/merge_item.html", log=log)


@bp.route("/verhalen/<int:story_id>/ontkoppel/<int:article_id>", methods=["POST"])
@login_required
def story_untie(story_id, article_id):
    clustering.untie_article_from_story(article_id, story_id)
    return redirect(url_for("admin.story_edit", story_id=story_id))


# ── Stories ───────────────────────────────────────────────────────────────────

@bp.route("/verhalen")
@login_required
def stories():
    stories = Story.query.order_by(Story.updated_at.desc()).all()
    return render_template("admin/stories.html", stories=stories)


@bp.route("/verhalen/<int:story_id>", methods=["GET", "POST"])
@login_required
def story_edit(story_id):
    story = Story.query.get_or_404(story_id)
    topics = Topic.query.order_by(Topic.name).all()
    if request.method == "POST":
        story.title = request.form["title"]
        description = request.form.get("description")
        if description != story.description:
            story.description_model = None
            description = llm.strip_summary_markers(description or "")
        story.description = description
        story.further_reading = request.form.get("further_reading")
        story.status = request.form.get("status", "active")
        topic_ids = request.form.getlist("topic_ids", type=int)
        story.topics = Topic.query.filter(Topic.id.in_(topic_ids)).all()
        db.session.commit()
        flash("Verhaal opgeslagen.", "success")
        return redirect(url_for("admin.story_edit", story_id=story.id))
    return render_template("admin/story_edit.html", story=story, topics=topics)


@bp.route("/verhalen/<int:story_id>/samenvatting", methods=["POST"])
@login_required
def story_summarize(story_id):
    story = Story.query.get_or_404(story_id)
    texts = [a.extracted_text for a in story.articles if a.extracted_text]
    if len(texts) < 2:
        flash("Minimaal 2 artikelen met tekst nodig voor samenvatting.", "error")
        return redirect(url_for("admin.story_edit", story_id=story_id))
    model = llm.choose_writing_model()
    if model and model != story.description_model:
        story.description_model = model
        db.session.commit()
    summary = llm.summarize_story(texts, model=model)
    if summary:
        story.description = summary
        story.description_model = model
        db.session.commit()
        flash("Samenvatting gegenereerd.", "success")
    else:
        flash("AI kon geen samenvatting genereren.", "error")
    return redirect(url_for("admin.story_edit", story_id=story_id))


# ── Statistics ───────────────────────────────────────────────────────────────

@bp.route("/statistieken")
@login_required
def stats():
    from sqlalchemy import func
    from ...models import Article

    sources = Source.query.order_by(Source.name).all()

    # Total article count per source
    counts = dict(
        db.session.query(Article.source_id, func.count(Article.id))
        .group_by(Article.source_id)
        .all()
    )

    # Oldest and newest article date per source
    oldest = dict(
        db.session.query(Article.source_id, func.min(Article.created_at))
        .group_by(Article.source_id)
        .all()
    )
    newest = dict(
        db.session.query(Article.source_id, func.max(Article.created_at))
        .group_by(Article.source_id)
        .all()
    )

    rows = []
    for s in sources:
        rows.append({
            "source":      s,
            "total":       counts.get(s.id, 0),
            "last_new":    s.last_fetch_new_count,
            "last_fetch":  s.last_successful_fetch,
            "failures":    s.consecutive_failures or 0,
            "first_seen":  oldest.get(s.id),
            "last_seen":   newest.get(s.id),
        })

    # Sort: failing first, then by total desc
    rows.sort(key=lambda r: (-r["failures"], -r["total"]))

    return render_template("admin/stats.html", rows=rows)


# ── Site settings (config.json) ───────────────────────────────────────────────

@bp.route("/instellingen", methods=["GET", "POST"])
@login_required
def settings():
    import json
    from ...config import Config

    cfg_path = Config.town_config_path()
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception:
        cfg = {}

    if request.method == "POST":
        # Region towns: one per line, strip blanks
        raw = request.form.get("region_towns", "")
        towns = [t.strip() for t in raw.splitlines() if t.strip()]
        cfg["region_towns"] = towns
        # Province name
        cfg["province"] = request.form.get("province", "").strip()
        # Province towns: one per line, strip blanks
        raw_pt = request.form.get("province_towns", "")
        province_towns = [t.strip() for t in raw_pt.splitlines() if t.strip()]
        cfg["province_towns"] = province_towns
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        flash("Instellingen opgeslagen.", "success")
        return redirect(url_for("admin.settings"))

    region_towns_text = "\n".join(cfg.get("region_towns", []))
    province_towns_text = "\n".join(cfg.get("province_towns", []))
    return render_template(
        "admin/settings.html",
        cfg=cfg,
        region_towns_text=region_towns_text,
        province_towns_text=province_towns_text,
    )


# ── Topics ────────────────────────────────────────────────────────────────────

@bp.route("/onderwerpen")
@login_required
def topics():
    all_topics = Topic.query.order_by(Topic.name).all()
    return render_template("admin/topics.html", topics=all_topics)


@bp.route("/onderwerpen/nieuw", methods=["POST"])
@login_required
def topic_new():
    name = request.form.get("name", "").strip()
    if name:
        existing = Topic.query.filter_by(name=name).first()
        if not existing:
            db.session.add(Topic(name=name, description=request.form.get("description")))
            db.session.commit()
    return redirect(url_for("admin.topics"))


@bp.route("/onderwerpen/<int:topic_id>/verwijder", methods=["POST"])
@login_required
def topic_delete(topic_id):
    topic = Topic.query.get_or_404(topic_id)
    db.session.delete(topic)
    db.session.commit()
    return redirect(url_for("admin.topics"))


# ── Topic section visibility ──────────────────────────────────────────────────

_VISIBILITY_SECTIONS = [
    ("show_local",    "Lokaal"),
    ("show_region",   "Regio"),
    ("show_province", "Provincie"),
    ("show_national", "Nationaal"),
    ("show_intl",     "Internationaal"),
    ("show_alles",    "Alles"),
]


@bp.route("/onderwerpen/zichtbaarheid", methods=["GET", "POST"])
@login_required
def topic_visibility():
    topics = Topic.query.order_by(Topic.name).all()

    if request.method == "POST":
        for topic in topics:
            for flag, _ in _VISIBILITY_SECTIONS:
                setattr(topic, flag, bool(request.form.get(f"{flag}_{topic.id}")))
        db.session.commit()
        flash("Zichtbaarheid opgeslagen.", "success")
        return redirect(url_for("admin.topic_visibility"))

    return render_template(
        "admin/topic_visibility.html",
        topics=topics,
        sections=_VISIBILITY_SECTIONS,
    )


# ── Suggested Topics ──────────────────────────────────────────────────────────

@bp.route("/onderwerpen/suggesties")
@login_required
def suggested_topics():
    pending = SuggestedTopic.query.filter_by(status="pending").order_by(
        SuggestedTopic.article_count.desc()
    ).all()
    return render_template("admin/suggested_topics.html", suggestions=pending)


@bp.route("/onderwerpen/suggesties/<int:suggestion_id>/keur-goed", methods=["POST"])
@login_required
def suggested_topic_approve(suggestion_id):
    suggestion = SuggestedTopic.query.get_or_404(suggestion_id)
    name = request.form.get("name", suggestion.name).strip()

    # Create real Topic (or find existing one with this name)
    topic = Topic.query.filter(db.func.lower(Topic.name) == name.lower()).first()
    if topic is None:
        topic = Topic(name=name)
        db.session.add(topic)
        db.session.flush()

    # Tag all articles that triggered this suggestion
    for article in suggestion.articles:
        if topic not in article.topics:
            article.topics.append(topic)

    suggestion.status = "approved"
    db.session.commit()
    flash(f"Onderwerp '{topic.name}' aangemaakt en toegewezen aan {suggestion.article_count} artikel(en).", "success")
    return redirect(url_for("admin.suggested_topics"))


@bp.route("/onderwerpen/suggesties/<int:suggestion_id>/afwijzen", methods=["POST"])
@login_required
def suggested_topic_reject(suggestion_id):
    suggestion = SuggestedTopic.query.get_or_404(suggestion_id)
    suggestion.status = "rejected"
    db.session.commit()
    return redirect(url_for("admin.suggested_topics"))


# ── Events ────────────────────────────────────────────────────────────────────

@bp.route("/agenda")
@login_required
def events():
    all_events = Event.query.order_by(Event.start_time.desc()).all()
    topics = Topic.query.order_by(Topic.name).all()
    return render_template("admin/events.html", events=all_events, topics=topics)


@bp.route("/agenda/nieuw", methods=["GET", "POST"])
@login_required
def event_new():
    topics = Topic.query.order_by(Topic.name).all()
    if request.method == "POST":
        from dateutil import parser as dateparser
        event = Event(
            title=request.form["title"],
            description=request.form.get("description"),
            location=request.form.get("location"),
            start_time=dateparser.parse(request.form["start_time"]),
            end_time=dateparser.parse(request.form["end_time"]) if request.form.get("end_time") else None,
            organizer=request.form.get("organizer"),
            contact_info=request.form.get("contact_info"),
            source_url=request.form.get("source_url"),
        )
        topic_ids = request.form.getlist("topic_ids", type=int)
        event.topics = Topic.query.filter(Topic.id.in_(topic_ids)).all()
        db.session.add(event)
        db.session.commit()
        flash("Evenement toegevoegd.", "success")
        return redirect(url_for("admin.events"))
    return render_template("admin/event_form.html", event=None, topics=topics)


@bp.route("/agenda/<int:event_id>/bewerk", methods=["GET", "POST"])
@login_required
def event_edit(event_id):
    event = Event.query.get_or_404(event_id)
    topics = Topic.query.order_by(Topic.name).all()
    if request.method == "POST":
        from dateutil import parser as dateparser
        event.title = request.form["title"]
        event.description = request.form.get("description")
        event.location = request.form.get("location")
        event.start_time = dateparser.parse(request.form["start_time"])
        event.end_time = dateparser.parse(request.form["end_time"]) if request.form.get("end_time") else None
        event.organizer = request.form.get("organizer")
        event.contact_info = request.form.get("contact_info")
        event.source_url = request.form.get("source_url")
        topic_ids = request.form.getlist("topic_ids", type=int)
        event.topics = Topic.query.filter(Topic.id.in_(topic_ids)).all()
        db.session.commit()
        flash("Evenement opgeslagen.", "success")
        return redirect(url_for("admin.events"))
    return render_template("admin/event_form.html", event=event, topics=topics)


@bp.route("/agenda/<int:event_id>/verwijder", methods=["POST"])
@login_required
def event_delete(event_id):
    event = Event.query.get_or_404(event_id)
    db.session.delete(event)
    db.session.commit()
    return redirect(url_for("admin.events"))


# ── Redactional posts ─────────────────────────────────────────────────────────

_TOPIC_SUGGESTIONS = ["nieuws", "column", "foto", "opinie"]
_PIN_SECTIONS = [
    ("pin_frontpage", "Voorpagina"),
    ("pin_lokaal",    "Lokaal"),
    ("pin_alles",     "Alles"),
    ("pin_regio",     "Regio"),
    ("pin_provincie", "Provincie"),
    ("pin_nationaal", "Nationaal"),
    ("pin_intl",      "Internationaal"),
]
_ALLOWED_IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg"}


def _save_upload(file):
    """Save uploaded image; return filename or None."""
    import uuid
    from pathlib import Path
    from ...config import Config
    if not file or not file.filename:
        return None
    ext = Path(file.filename).suffix.lower()
    if ext not in _ALLOWED_IMAGE_EXT:
        return None
    filename = f"{uuid.uuid4().hex}{ext}"
    uploads_dir = Config.uploads_path()
    uploads_dir.mkdir(parents=True, exist_ok=True)
    file.save(uploads_dir / filename)
    return filename


@bp.route("/redactie/")
@login_required
def redactie_posts():
    posts = RedactionalPost.query.order_by(RedactionalPost.published_at.desc()).all()
    return render_template("admin/redactie_posts.html", posts=posts)


@bp.route("/redactie/nieuw", methods=["GET", "POST"])
@login_required
def redactie_post_new():
    if request.method == "POST":
        filename = _save_upload(request.files.get("image"))
        post = RedactionalPost(
            topic        = request.form.get("topic", "nieuws").strip() or "nieuws",
            title        = request.form.get("title", "").strip(),
            content      = request.form.get("content", "").strip(),
            image_path   = filename,
            image_alt    = request.form.get("image_alt", "").strip() or None,
            footer       = request.form.get("footer", "van de redactie").strip() or "van de redactie",
            published_at = datetime.fromisoformat(request.form["published_at"]),
            visible      = bool(request.form.get("visible")),
            hide         = bool(request.form.get("hide")),
            pinned       = bool(request.form.get("pinned")),
            pin_position = int(request.form.get("pin_position") or 0),
            pin_expires_at = (
                datetime.fromisoformat(request.form["pin_expires_at"])
                if request.form.get("pin_expires_at") else None
            ),
        )
        for flag, _ in _PIN_SECTIONS:
            setattr(post, flag, bool(request.form.get(flag)))
        db.session.add(post)
        db.session.commit()
        flash("Post aangemaakt.", "success")
        return redirect(url_for("admin.redactie_posts"))
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M")
    return render_template("admin/redactie_post_form.html",
                           post=None, now=now,
                           topic_suggestions=_TOPIC_SUGGESTIONS,
                           pin_sections=_PIN_SECTIONS)


@bp.route("/redactie/<int:post_id>/bewerken", methods=["GET", "POST"])
@login_required
def redactie_post_edit(post_id):
    post = RedactionalPost.query.get_or_404(post_id)
    if request.method == "POST":
        new_file = _save_upload(request.files.get("image"))
        if new_file:
            # Delete old image if replaced
            if post.image_path:
                from pathlib import Path
                from ...config import Config
                old = Config.uploads_path() / post.image_path
                if old.exists():
                    old.unlink()
            post.image_path = new_file
        elif not request.form.get("keep_image"):
            # Explicit removal requested
            if post.image_path:
                from pathlib import Path
                from ...config import Config
                old = Config.uploads_path() / post.image_path
                if old.exists():
                    old.unlink()
            post.image_path = None

        post.topic        = request.form.get("topic", "nieuws").strip() or "nieuws"
        post.title        = request.form.get("title", "").strip()
        post.content      = request.form.get("content", "").strip()
        post.image_alt    = request.form.get("image_alt", "").strip() or None
        post.footer       = request.form.get("footer", "van de redactie").strip() or "van de redactie"
        post.published_at = datetime.fromisoformat(request.form["published_at"])
        post.visible      = bool(request.form.get("visible"))
        post.hide         = bool(request.form.get("hide"))
        post.pinned       = bool(request.form.get("pinned"))
        post.pin_position = int(request.form.get("pin_position") or 0)
        post.pin_expires_at = (
            datetime.fromisoformat(request.form["pin_expires_at"])
            if request.form.get("pin_expires_at") else None
        )
        for flag, _ in _PIN_SECTIONS:
            setattr(post, flag, bool(request.form.get(flag)))
        db.session.commit()
        flash("Post opgeslagen.", "success")
        return redirect(url_for("admin.redactie_posts"))
    return render_template("admin/redactie_post_form.html",
                           post=post,
                           now=post.published_at.strftime("%Y-%m-%dT%H:%M"),
                           topic_suggestions=_TOPIC_SUGGESTIONS,
                           pin_sections=_PIN_SECTIONS)


@bp.route("/redactie/<int:post_id>/snel-opslaan", methods=["POST"])
@login_required
def redactie_post_quick_save(post_id):
    """Toggle visible / hide from the overview table checkboxes."""
    post = RedactionalPost.query.get_or_404(post_id)
    post.visible = bool(request.form.get("visible"))
    post.hide    = bool(request.form.get("hide"))
    db.session.commit()
    return redirect(url_for("admin.redactie_posts"))


@bp.route("/redactie/<int:post_id>/maak-artikel", methods=["POST"])
@login_required
def redactie_post_make_article(post_id):
    """Create a normal Article from this editorial post."""
    import hashlib
    from ...config import Config
    from ...blueprints.main.views import slugify

    post = RedactionalPost.query.get_or_404(post_id)
    site_url = Config.SITE_URL or "https://localhost"

    # Find or create the built-in "Redactie" source
    source = Source.query.filter_by(name="Redactie").first()
    if not source:
        source = Source(
            name="Redactie",
            base_url=site_url,
            active=True,
            type="rss",
        )
        db.session.add(source)
        db.session.flush()  # get source.id before using it
    post_url = f"{site_url}/redactie/{post.id}/{slugify(post.title or '')}"
    url_hash = hashlib.sha256(f"{post_url}|{source.id}".encode()).hexdigest()

    # Don't create duplicates
    existing = Article.query.filter_by(hash=url_hash).first()
    if existing:
        flash("Er bestaat al een artikel voor dit bericht.", "warning")
        return redirect(url_for("admin.redactie_post_edit", post_id=post_id))

    article = Article(
        source_id       = source.id,
        url             = post_url,
        title           = post.title,
        summary         = post.content or "",
        extracted_text  = post.content or "",
        published_at    = post.published_at,
        hash            = url_hash,
        geo_scope       = "local",
        skip_extraction = True,
    )
    db.session.add(article)
    db.session.commit()
    flash(f"Artikel #{article.id} aangemaakt.", "success")
    return redirect(url_for("admin.redactie_post_edit", post_id=post_id))


@bp.route("/redactie/<int:post_id>/verwijder", methods=["POST"])
@login_required
def redactie_post_delete(post_id):
    post = RedactionalPost.query.get_or_404(post_id)
    if post.image_path:
        from pathlib import Path
        from ...config import Config
        img = Config.uploads_path() / post.image_path
        if img.exists():
            img.unlink()
    db.session.delete(post)
    db.session.commit()
    flash("Post verwijderd.", "success")
    return redirect(url_for("admin.redactie_posts"))


# ── Opinion moderation ────────────────────────────────────────────────────────

@bp.route("/opinie")
@login_required
def opinie():
    from ...models import Opinion, ContactMessage
    pending   = Opinion.query.filter_by(status="pending").order_by(Opinion.created_at.asc()).all()
    published = Opinion.query.filter_by(status="published").order_by(Opinion.published_at.desc()).limit(20).all()
    contact_messages = ContactMessage.query.order_by(ContactMessage.read.asc(), ContactMessage.created_at.desc()).limit(50).all()
    return render_template("admin/opinie.html",
                           pending=pending, published=published,
                           contact_messages=contact_messages)


@bp.route("/opinie/<int:opinion_id>/approve", methods=["POST"])
@login_required
def opinie_approve(opinion_id):
    from ...models import Opinion
    from datetime import datetime, timezone
    op = Opinion.query.get_or_404(opinion_id)
    op.status       = "published"
    op.published_at = datetime.now(timezone.utc)
    db.session.commit()
    flash(f'"{op.title}" gepubliceerd.', "success")
    return redirect(url_for("admin.opinie"))


@bp.route("/opinie/<int:opinion_id>/reject", methods=["POST"])
@login_required
def opinie_reject(opinion_id):
    from ...models import Opinion
    op = Opinion.query.get_or_404(opinion_id)
    op.status = "rejected"
    db.session.commit()
    flash(f'"{op.title}" afgewezen / ingetrokken.', "info")
    return redirect(url_for("admin.opinie"))


@bp.route("/contact/<int:msg_id>/read", methods=["POST"])
@login_required
def contact_read(msg_id):
    from ...models import ContactMessage
    msg = ContactMessage.query.get_or_404(msg_id)
    msg.read = True
    db.session.commit()
    return redirect(url_for("admin.opinie"))


@bp.route("/verwijdering")
@login_required
def verwijdering_list():
    from ...models import ArticleHold, LegalHold, RemovalRequest
    from ...services import mailer, removal
    pending = RemovalRequest.query.filter_by(status="pending").order_by(RemovalRequest.created_at.asc()).all()
    done    = RemovalRequest.query.filter(RemovalRequest.status != "pending").order_by(RemovalRequest.updated_at.desc()).limit(50).all()
    # Probable spam at the bottom.
    pending.sort(key=lambda r: r.triage == "spam")
    return render_template("admin/verwijdering_list.html", pending=pending, done=done,
                           articles={r.id: removal.find_article(r) for r in pending},
                           holds=ArticleHold.query.filter_by(ended=None).order_by(ArticleHold.id).all(),
                           address=removal.sender_address, mail_on=mailer.enabled(),
                           kept=LegalHold.query.filter_by(ended_at=None).order_by(LegalHold.review_on).all(),
                           today=datetime.now().date())


@bp.route("/verwijdering/artikel/<int:article_id>/<action>", methods=["POST"])
@login_required
def verwijdering_article(article_id, action):
    """Hide an article for now, show it again, or take it down for good."""
    from ...services import hold
    from ..main.views import slugify
    article = db.get_or_404(Article, article_id)
    req_id = request.form.get("request_id", type=int)
    slug = slugify(article.title or "")
    try:
        if action == "verbergen" and article.summary:
            n, done = hold.hide(article, request_id=req_id), "tijdelijk verborgen"
        elif action == "terugzetten":
            n, done = hold.show_again(article), "teruggezet"
        elif action == "verwijderen":
            n, done = hold.remove(article, f"verwijderverzoek {req_id}" if req_id else "verwijderd door de redactie"), "definitief verwijderd"
        else:
            abort(400)
    except ValueError as exc:
        db.session.rollback()
        flash(f"Niet gelukt: {exc}", "error")
        return redirect(url_for("admin.verwijdering_list"))
    db.session.commit()
    hold.refresh_public_page(article_id, slug)
    flash(f"{n} artikel(en) {done}.", "success")
    return redirect(url_for("admin.verwijdering_list"))


@bp.route("/verwijdering/bewaren", methods=["POST"])
@login_required
def verwijdering_keep():
    """Keep something past its period for a legal reason, or erase it sooner."""
    from ...models import LegalHold
    from ...services import retention
    back = redirect(url_for("admin.verwijdering_list") + "#bewaren")
    kind, object_id = request.form.get("kind"), request.form.get("object_id", type=int)
    if kind not in LegalHold.KINDS or not object_id:
        flash("Kies een soort en vul een nummer in.", "error")
        return back
    if request.form.get("action") == "wissen":
        try:
            n = retention.erase(kind, object_id)
        except ValueError as exc:
            flash(f"Niet gewist: {exc}.", "error")
            return back
        flash(f"{n} item(s) gewist." if n else "Niets gevonden om te wissen.", "success" if n else "error")
        return back
    reason = request.form.get("reason", "").strip()
    try:
        review_on = datetime.strptime(request.form.get("review_on", ""), "%Y-%m-%d").date()
    except ValueError:
        review_on = None
    if not reason or not review_on:
        flash("Vul een reden en een controledatum in.", "error")
        return back
    db.session.add(LegalHold(kind=kind, object_id=object_id, reason=reason[:1000], review_on=review_on))
    db.session.commit()
    flash("Wordt langer bewaard.", "success")
    return back


@bp.route("/verwijdering/bewaren/<int:hold_id>/<action>", methods=["POST"])
@login_required
def verwijdering_keep_change(hold_id, action):
    from ...models import LegalHold
    kept = db.get_or_404(LegalHold, hold_id)
    if action == "beeindigen":
        kept.ended_at = datetime.now(timezone.utc)
        flash("Beëindigd: de gewone bewaartermijn geldt weer.", "success")
    elif action == "verlengen":
        try:
            kept.review_on = datetime.strptime(request.form.get("review_on", ""), "%Y-%m-%d").date()
        except ValueError:
            flash("Vul een datum in.", "error")
            return redirect(url_for("admin.verwijdering_list") + "#bewaren")
        kept.reminded_at = None
        flash("Nieuwe controledatum opgeslagen.", "success")
    else:
        abort(400)
    db.session.commit()
    return redirect(url_for("admin.verwijdering_list") + "#bewaren")


@bp.route("/verwijdering/<int:req_id>/update", methods=["POST"])
@login_required
def verwijdering_update(req_id):
    from ...models import RemovalRequest
    from datetime import datetime, timezone
    req = RemovalRequest.query.get_or_404(req_id)
    req.status      = request.form.get("status", req.status)
    req.admin_notes = request.form.get("admin_notes", "").strip() or None
    req.updated_at  = datetime.now(timezone.utc)
    db.session.commit()
    return redirect(url_for("admin.verwijdering_list"))


@bp.route("/regels/<int:rule_id>/bewerk", methods=["POST"])
@login_required
def rule_edit(rule_id):
    """Save a manually edited rule definition."""
    rule = ExtractionRule.query.get_or_404(rule_id)
    rule.rule_type = request.form.get("rule_type", rule.rule_type)
    rule.rule_definition = request.form.get("rule_definition", "").strip()
    db.session.commit()
    flash("Regel opgeslagen — controleer het voorbeeld.", "info")
    return redirect(url_for("admin.rule_preview", rule_id=rule.id))


@bp.route("/regels/<int:rule_id>/heuristiek", methods=["POST"])
@login_required
def rule_suggest_heuristic(rule_id):
    """Generate a rule using algorithmic pattern analysis (no LLM)."""
    rule = ExtractionRule.query.get_or_404(rule_id)
    source = rule.source

    if rule.approved:
        flash("Kan een goedgekeurde regel niet overschrijven. Gebruik '+ Nieuwe variant genereren'.", "error")
        return redirect(url_for("admin.rule_preview", rule_id=rule.id))

    sample_url = ""
    if rule.rule_purpose in ("links", "events"):
        html = extractor.get_listing_html(source)
    else:
        sample_url = request.form.get("sample_url", "").strip()
        if sample_url:
            if "://" not in sample_url:
                sample_url = "https://" + sample_url
            html = extractor._fetch_html(sample_url, source)
        else:
            html = extractor.get_article_sample_html(source)

    if not html:
        flash("Kon de pagina niet ophalen voor analyse.", "error")
        return redirect(url_for("admin.rule_preview", rule_id=rule.id))

    result = extractor.suggest_rule_heuristic(source, rule.rule_purpose, html)
    if result:
        rule.rule_type = result["rule_type"]
        rule.rule_definition = result["rule_definition"]
        db.session.commit()
        flash("Heuristisch gegenereerd — controleer het voorbeeld en pas zo nodig aan.", "info")
    else:
        flash("Geen duidelijk patroon gevonden. Voer de selector handmatig in.", "error")
    return redirect(url_for("admin.rule_preview", rule_id=rule.id,
                            sample_url=sample_url or ""))


@bp.route("/bronnen/<int:source_id>/heuristiek-nieuw/<purpose>", methods=["POST"])
@login_required
def rule_suggest_heuristic_new(source_id, purpose):
    """Create a new pending rule and fill it via heuristic analysis."""
    source = Source.query.get_or_404(source_id)
    if purpose not in ("links", "content", "events"):
        abort(400)
    new_rule = ExtractionRule(
        source_id=source.id, rule_type="css_selector", rule_definition="",
        approved=False, scope="persistent", rule_purpose=purpose,
    )
    db.session.add(new_rule)
    db.session.flush()
    return redirect(url_for("admin.rule_suggest_heuristic", rule_id=new_rule.id), code=307)


# ── Watched URLs ──────────────────────────────────────────────────────────────

@bp.route("/volgen")
@login_required
def watched_urls():
    from ...models import WatchedURL
    from ...services.watcher import snapshot_count
    entries = WatchedURL.query.order_by(WatchedURL.created_at.desc()).all()
    counts = {e.id: snapshot_count(e.url) for e in entries}
    return render_template("admin/watched_urls.html", entries=entries, counts=counts)


@bp.route("/volgen/nieuw", methods=["POST"])
@login_required
def watched_url_new():
    from ...models import WatchedURL
    url = request.form.get("url", "").strip()
    if url and "://" not in url:
        url = "https://" + url
    label = request.form.get("label", "").strip() or None
    render_js = bool(request.form.get("render_js"))
    if url:
        if not WatchedURL.query.filter_by(url=url).first():
            db.session.add(WatchedURL(url=url, label=label, render_js=render_js))
            db.session.commit()
            flash("URL toegevoegd.", "success")
        else:
            flash("URL staat al in de lijst.", "info")
    return redirect(url_for("admin.watched_urls"))


@bp.route("/volgen/<int:entry_id>/verwijder", methods=["POST"])
@login_required
def watched_url_delete(entry_id):
    from ...models import WatchedURL
    entry = WatchedURL.query.get_or_404(entry_id)
    db.session.delete(entry)
    db.session.commit()
    flash("URL verwijderd.", "info")
    return redirect(url_for("admin.watched_urls"))


@bp.route("/volgen/<int:entry_id>/toggle", methods=["POST"])
@login_required
def watched_url_toggle(entry_id):
    from ...models import WatchedURL
    entry = WatchedURL.query.get_or_404(entry_id)
    entry.active = not entry.active
    db.session.commit()
    return redirect(url_for("admin.watched_urls"))


@bp.route("/volgen/<int:entry_id>/ophalen", methods=["POST"])
@login_required
def watched_url_fetch(entry_id):
    from ...models import WatchedURL
    from ...services.watcher import fetch_watched_url
    from datetime import datetime, timezone
    entry = WatchedURL.query.get_or_404(entry_id)
    ok = fetch_watched_url(entry)
    if ok:
        entry.last_fetched_at = datetime.now(timezone.utc)
        db.session.commit()
        flash(f"Snapshot opgeslagen voor '{entry.label or entry.url[:60]}'.", "success")
    else:
        flash("Kon de URL niet ophalen.", "error")
    return redirect(url_for("admin.watched_urls"))


@bp.route("/volgen/ophalen-alles", methods=["POST"])
@login_required
def watched_urls_fetch_all():
    from ...models import WatchedURL
    from ...services.watcher import fetch_watched_url
    from datetime import datetime, timezone
    entries = WatchedURL.query.filter_by(active=True).all()
    ok_count = 0
    for entry in entries:
        if fetch_watched_url(entry):
            entry.last_fetched_at = datetime.now(timezone.utc)
            ok_count += 1
    db.session.commit()
    flash(f"{ok_count} van {len(entries)} URL's opgehaald.", "success")
    return redirect(url_for("admin.watched_urls"))


# ── Frontpage ─────────────────────────────────────────────────────────────────

_FRONTPAGE_RULES = [
    ("always_in",  "Altijd op voorpagina"),
    ("depends",    "LLM beslist"),
    ("always_out", "Nooit op voorpagina"),
]
_HOMEPAGE_VIEW_RULES = [
    ("uitgelicht", "Uitgelicht"),
    ("vandaag",    "Vandaag"),
    ("week",       "Week"),
    ("lokaal",     "Lokaal nieuws"),
]


@bp.route("/voorpagina", methods=["GET", "POST"])
@login_required
def frontpage_settings():
    """Frontpage admin: topic rules + LLM prompt editor + go-live toggle."""
    from ...services.frontpage import get_homepage_view, set_homepage_view
    from ...services.llm import _DEFAULT_FRONTPAGE_PROMPT
    topics = Topic.query.order_by(Topic.name).all()
    enabled = SiteSetting.get("frontpage_enabled", "0") == "1"
    llm_prompt = SiteSetting.get("frontpage_llm_prompt", "")
    homepage_view = get_homepage_view()

    if request.method == "POST":
        action = request.form.get("action")

        if action == "save_rules":
            for topic in topics:
                rule = request.form.get(f"rule_{topic.id}", "depends")
                if rule in ("always_in", "always_out", "depends"):
                    topic.frontpage_rule = rule
            db.session.commit()
            flash("Regels opgeslagen.", "success")

        elif action == "save_prompt":
            prompt = request.form.get("llm_prompt", "").strip()
            SiteSetting.set("frontpage_llm_prompt", prompt)
            flash("Prompt opgeslagen.", "success")

        elif action == "reset_prompt":
            SiteSetting.set("frontpage_llm_prompt", "")
            flash("Prompt gereset naar standaard.", "success")

        elif action == "enable":
            set_homepage_view("uitgelicht")
            flash("Homepagina staat nu op Uitgelicht.", "success")

        elif action == "disable":
            set_homepage_view("lokaal")
            flash("Homepagina staat nu op lokaal nieuws.", "success")

        elif action == "save_homepage_view":
            from ...services.frontpage import HOMEPAGE_VIEW_CHOICES
            selected = request.form.get("homepage_view", "").strip().lower()
            if selected in HOMEPAGE_VIEW_CHOICES:
                set_homepage_view(selected)
                labels = {"uitgelicht": "Uitgelicht", "vandaag": "Vandaag",
                          "week": "Week", "lokaal": "Lokaal nieuws"}
                flash(f"Homepagina ingesteld op {labels.get(selected, selected)}.", "success")
            else:
                flash("Ongeldige homepage-keuze.", "error")

        return redirect(url_for("admin.frontpage_settings"))

    return render_template(
        "admin/frontpage.html",
        topics=topics,
        rules=_FRONTPAGE_RULES,
        homepage_rules=_HOMEPAGE_VIEW_RULES,
        homepage_view=homepage_view,
        enabled=enabled,
        llm_prompt=llm_prompt,
        default_prompt=_DEFAULT_FRONTPAGE_PROMPT,
    )


@bp.route("/voorpagina/preview")
@login_required
def frontpage_preview():
    """Dry-run preview: show what the frontpage would look like without changing DB."""
    from ...services.frontpage import update_frontpage, evaluate_pending
    from ..main.views import _sources_by_url

    # Evaluate any pending national articles first (reads/writes frontpage_worthy)
    evaluate_pending(current_app._get_current_object())

    articles = update_frontpage(current_app._get_current_object(), dry_run=True)
    topics = Topic.query.order_by(Topic.name).all()

    return render_template(
        "admin/frontpage_preview.html",
        articles=articles,
        topics=topics,
        sources_by_url=_sources_by_url(articles),
        count=len(articles),
    )


# ── Nieuws lanes (Vandaag / Week) ─────────────────────────────────────────────

@bp.route("/nieuws-lanes", methods=["GET", "POST"])
@login_required
def news_lanes():
    """Editorial admin for Vandaag and Week algorithm-driven lanes."""
    from ...models.news_lane import NewsLaneItem, LANE_TODAY, LANE_WEEK
    from ...services.news_lanes import recompute_lane, get_lane_items

    if request.method == "POST":
        action = request.form.get("action")
        item_id = request.form.get("item_id", type=int)

        if action in ("pin", "unpin", "suppress", "unsuppress", "remove") and item_id:
            item = NewsLaneItem.query.get_or_404(item_id)
            if action == "pin":
                item.pinned = True
                item.editorial_note = item.editorial_note or "pinned"
            elif action == "unpin":
                item.pinned = False
                if item.editorial_note == "pinned":
                    item.editorial_note = None
            elif action == "suppress":
                item.suppressed = True
            elif action == "unsuppress":
                item.suppressed = False
            elif action == "remove":
                item.removed_at = datetime.now(timezone.utc).replace(tzinfo=None)
            db.session.commit()
            flash("Opgeslagen.", "success")

        elif action == "add_article":
            lane = request.form.get("lane", "").strip()
            article_id = request.form.get("article_id", type=int)
            note = request.form.get("note", "").strip() or "handmatig toegevoegd"
            if lane in (LANE_TODAY, LANE_WEEK) and article_id:
                art = Article.query.get(article_id)
                if art:
                    item = NewsLaneItem(
                        lane=lane,
                        article_id=article_id,
                        pinned=True,
                        editorial_note=note,
                        computed_at=datetime.utcnow(),
                        blend_score=1.0,
                    )
                    db.session.add(item)
                    db.session.commit()
                    flash(f"Artikel '{art.title[:60]}' toegevoegd aan {lane}.", "success")
                else:
                    flash("Artikel niet gevonden.", "error")
            else:
                flash("Ongeldige invoer.", "error")

        elif action == "add_story":
            lane = request.form.get("lane", "").strip()
            story_id = request.form.get("story_id", type=int)
            note = request.form.get("note", "").strip() or "handmatig toegevoegd"
            if lane in (LANE_TODAY, LANE_WEEK) and story_id:
                story = Story.query.get(story_id)
                if story:
                    item = NewsLaneItem(
                        lane=lane,
                        story_id=story_id,
                        pinned=True,
                        editorial_note=note,
                        computed_at=datetime.utcnow(),
                        blend_score=1.0,
                    )
                    db.session.add(item)
                    db.session.commit()
                    flash(f"Verhaal '{story.title[:60]}' toegevoegd aan {lane}.", "success")
                else:
                    flash("Verhaal niet gevonden.", "error")
            else:
                flash("Ongeldige invoer.", "error")

        elif action in ("regenerate_today", "regenerate_week", "regenerate_all"):
            if action in ("regenerate_today", "regenerate_all"):
                n = recompute_lane(None, LANE_TODAY)
                flash(f"Vandaag opnieuw berekend: {n} items.", "success")
            if action in ("regenerate_week", "regenerate_all"):
                n = recompute_lane(None, LANE_WEEK)
                flash(f"Week opnieuw berekend: {n} items.", "success")

        return redirect(url_for("admin.news_lanes"))

    # GET: load items for both lanes (all, including suppressed/removed for admin view)
    today_items = (
        NewsLaneItem.query
        .filter(NewsLaneItem.lane == LANE_TODAY, NewsLaneItem.removed_at.is_(None))
        .order_by(NewsLaneItem.pinned.desc(), db.func.coalesce(NewsLaneItem.blend_score, 0).desc())
        .all()
    )
    week_items = (
        NewsLaneItem.query
        .filter(NewsLaneItem.lane == LANE_WEEK, NewsLaneItem.removed_at.is_(None))
        .order_by(NewsLaneItem.pinned.desc(), db.func.coalesce(NewsLaneItem.blend_score, 0).desc())
        .all()
    )
    return render_template(
        "admin/news_lanes.html",
        today_items=today_items,
        week_items=week_items,
        LANE_TODAY=LANE_TODAY,
        LANE_WEEK=LANE_WEEK,
    )


# ── Redactie Agenda ───────────────────────────────────────────────────────────

@bp.route("/redactie-agenda")
@login_required
def redactie_agenda():
    events = RedactieEvent.query.order_by(RedactieEvent.start_time.desc()).all()
    return render_template("admin/redactie_agenda.html", events=events)


def _parse_import_input() -> dict | None:
    """Fetch/OCR/parse raw admin input (URL, text, or image) into a structured event dict."""
    from ...services import llm as _llm

    image = request.files.get("import_image")
    if image and image.filename:
        image_bytes = image.read()
        mime_type = image.content_type or "image/jpeg"
        return _llm.parse_event_image(image_bytes, mime_type)

    url = request.form.get("import_url", "").strip()
    if url:
        import httpx
        from bs4 import BeautifulSoup
        try:
            resp = httpx.get(url, timeout=15, follow_redirects=True,
                             headers={"User-Agent": "lokaalnieuws/1.0"})
            resp.raise_for_status()
        except Exception as exc:
            flash(f"Kon URL niet ophalen: {exc}", "error")
            return None
        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "header"]):
            tag.decompose()
        text = soup.get_text(separator="\n", strip=True)
        parsed = _llm.parse_event_raw(text)
        if parsed and not parsed.get("source_url"):
            parsed["source_url"] = url
        return parsed

    text = request.form.get("import_text", "").strip()
    if text:
        return _llm.parse_event_raw(text)

    return None


def _format_dt_local(iso_str: str) -> str:
    """Convert an ISO 8601 string from the LLM to datetime-local input format."""
    if not iso_str:
        return ""
    try:
        from dateutil import parser as _dp
        return _dp.parse(iso_str).strftime("%Y-%m-%dT%H:%M")
    except Exception:
        return ""


@bp.route("/redactie-agenda/nieuw", methods=["GET", "POST"])
@login_required
def redactie_agenda_new():
    topics = Topic.query.order_by(Topic.name).all()
    prefilled = {}

    if request.method == "POST":
        step = request.form.get("step", "save")

        if step == "parse":
            raw = _parse_import_input()
            if raw:
                prefilled = {
                    "title":        raw.get("title", ""),
                    "description":  raw.get("description") or "",
                    "location":     raw.get("location") or "",
                    "start_time":   _format_dt_local(raw.get("start_time") or ""),
                    "end_time":     _format_dt_local(raw.get("end_time") or ""),
                    "organizer":    raw.get("organizer") or "",
                    "contact_info": raw.get("contact_info") or "",
                    "source_url":   raw.get("source_url") or "",
                }
                if not prefilled["title"]:
                    flash("Kon geen evenement herkennen in de invoer.", "error")
                    prefilled = {}
            return render_template("admin/redactie_agenda_form.html",
                                   event=None, topics=topics, prefilled=prefilled)

        # step == "save"
        return _save_redactie_event(None, topics)

    return render_template("admin/redactie_agenda_form.html",
                           event=None, topics=topics, prefilled=prefilled)


@bp.route("/redactie-agenda/<int:event_id>/bewerk", methods=["GET", "POST"])
@login_required
def redactie_agenda_edit(event_id):
    event = db.session.get(RedactieEvent, event_id) or abort(404)
    topics = Topic.query.order_by(Topic.name).all()

    if request.method == "POST":
        return _save_redactie_event(event, topics)

    return render_template("admin/redactie_agenda_form.html",
                           event=event, topics=topics, prefilled={})


@bp.route("/redactie-agenda/<int:event_id>/verwijder", methods=["POST"])
@login_required
def redactie_agenda_delete(event_id):
    event = db.session.get(RedactieEvent, event_id) or abort(404)
    db.session.delete(event)
    db.session.commit()
    flash("Evenement verwijderd.", "success")
    return redirect(url_for("admin.redactie_agenda"))


def _save_redactie_event(event, topics):
    from dateutil import parser as _dp

    title = request.form.get("title", "").strip()
    if not title:
        flash("Titel is verplicht.", "error")
        return render_template("admin/redactie_agenda_form.html",
                               event=event, topics=topics, prefilled=dict(request.form))

    start_raw = request.form.get("start_time", "").strip()
    try:
        start_time = _dp.parse(start_raw)
    except Exception:
        flash("Ongeldige begintijd.", "error")
        return render_template("admin/redactie_agenda_form.html",
                               event=event, topics=topics, prefilled=dict(request.form))

    end_raw = request.form.get("end_time", "").strip()
    end_time = None
    if end_raw:
        try:
            end_time = _dp.parse(end_raw)
        except Exception:
            pass  # end time is optional; ignore parse errors

    if event is None:
        event = RedactieEvent()
        db.session.add(event)

    event.title        = title
    event.description  = request.form.get("description", "").strip() or None
    event.location     = request.form.get("location", "").strip() or None
    event.start_time   = start_time
    event.end_time     = end_time
    event.organizer    = request.form.get("organizer", "").strip() or None
    event.contact_info = request.form.get("contact_info", "").strip() or None
    event.source_url   = request.form.get("source_url", "").strip() or None
    event.published    = bool(request.form.get("published"))

    topic_ids = [int(x) for x in request.form.getlist("topic_ids") if x.isdigit()]
    event.topics = Topic.query.filter(Topic.id.in_(topic_ids)).all() if topic_ids else []

    db.session.commit()

    # If no external source_url was provided, point source_url at our own
    # canonical event page — the ID is only available after the first commit.
    if not event.source_url:
        from ..main.views import slugify as _slugify
        event.source_url = url_for(
            "main.redactie_event_detail",
            event_id=event.id,
            slug=_slugify(event.title or ""),
            _external=True,
        )
        db.session.commit()

    flash("Evenement opgeslagen.", "success")
    return redirect(url_for("admin.redactie_agenda"))


# ── Internal helpers ──────────────────────────────────────────────────────────

def _create_initial_rules(source: Source) -> None:
    """Create blank pending extraction rules for a newly created source."""
    required = _REQUIRED_PURPOSES.get(source.type, set())
    for purpose in required:
        db.session.add(ExtractionRule(
            source_id=source.id, rule_type="css_selector", rule_definition="",
            approved=False, scope="persistent", rule_purpose=purpose,
        ))


# ── Dossiers ──────────────────────────────────────────────────────────────────

@bp.route("/dossiers/refresh", methods=["POST"])
@login_required
def dossiers_refresh():
    from ...blueprints.dossiers.views import refresh_all_dossiers
    count = refresh_all_dossiers()
    flash(f"{count} dossier(s) vernieuwd.", "success")
    return redirect(url_for("admin.dashboard"))
