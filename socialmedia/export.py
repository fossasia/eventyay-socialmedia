import csv
import io
import logging
import re
from datetime import timedelta

import pytz
from django.db.models import Q
from django.utils import timezone
from django.utils.timezone import is_naive, make_aware

logger = logging.getLogger(__name__)

try:
    from eventyay.base.models.submission import SubmissionStates
except ImportError:
    SubmissionStates = None

# ---------------------------------------------------------------------------
# Baked-in default templates (used when no custom template is saved)
# ---------------------------------------------------------------------------

DEFAULT_TEMPLATES = {
    "cfp": {
        "announcement": (
            "📢 Submit your proposals for {event_name}! "
            "The deadline is {cfp_deadline}. Apply here: {cfp_link} {hashtags}"
        ),
        "reminder": (
            "⏰ CFP Closing Soon for {event_name}! Only a few days left "
            "({cfp_deadline}) to submit your proposals: {cfp_link} {hashtags}"
        ),
        "final_call": (
            "🚨 Final Call for Proposals for {event_name}! Submissions close on "
            "{cfp_deadline}. Submit now: {cfp_link} {hashtags}"
        ),
    },
    "speaker": {
        "announcement": (
            "🎤 Meet our speaker {speaker_name} {speaker_social_handle} at {event_name}! "
            "They'll be presenting '{talk_title}'. "
            "Learn more: {speaker_link} {hashtags}"
        ),
        "reminder": (
            "🗓 Don't miss {speaker_name} {speaker_social_handle} speaking on '{talk_title}' "
            "at {event_name}! Check session details: {speaker_link} {hashtags}"
        ),
        "final_call": (
            "🔥 Spotlight on {speaker_name} {speaker_social_handle} presenting '{talk_title}' at "
            "{event_name}! Catch them live: {speaker_link} {hashtags}"
        ),
    },
    "session": {
        "announcement": (
            "🗓 Coming up at {event_name}: '{talk_title}' by {speaker_names} {speaker_social_handles} "
            "in {talk_room} at {talk_start_time}. Don't miss it! {talk_link} {hashtags}"
        ),
        "reminder": (
            "⏰ Session starting soon! '{talk_title}' by {speaker_names} {speaker_social_handles} "
            "begins at {talk_start_time} in {talk_room}. {talk_link} {hashtags}"
        ),
        "final_call": (
            "🔥 Starting now! '{talk_title}' by {speaker_names} {speaker_social_handles} "
            "in {talk_room}. Join live: {talk_link} {hashtags}"
        ),
    },
    "ticket": {
        "announcement": (
            "🎟 Get your {ticket_name} tickets for {event_name}! "
            "Only {ticket_price} — grab yours now: {ticket_link} {hashtags}"
        ),
        "reminder": (
            "⚡ Ticket Reminder: Don't miss out on {ticket_name} for {event_name}! "
            "Get tickets now: {ticket_link} {hashtags}"
        ),
        "final_call": (
            "🔥 Last chance! {ticket_name} tickets for {event_name} "
            "selling fast. Grab yours: {ticket_link} {hashtags}"
        ),
    },
    "schedule": {
        "announcement": (
            "📅 The full schedule for {event_name} is now live! "
            "Plan your days: {schedule_link} {hashtags}"
        ),
        "reminder": (
            "🗓 Check out the schedule for {event_name} and bookmark "
            "your favorite sessions: {schedule_link} {hashtags}"
        ),
    },
}

# ---------------------------------------------------------------------------
# Supported social media platforms
# ---------------------------------------------------------------------------

PLATFORMS = {
    "twitter": "X / Twitter",
    "linkedin": "LinkedIn",
    "telegram": "Telegram",
    "mastodon": "Mastodon",
    "bluesky": "Bluesky",
}

# Platform-specific default template overrides.
# Keys mirror DEFAULT_TEMPLATES; any missing key falls back to DEFAULT_TEMPLATES.
# Twitter/Bluesky templates are trimmed for character limits (280 and 300).
# Telegram/LinkedIn templates allow richer formatting.

PLATFORM_DEFAULT_TEMPLATES = {
    "bluesky": {
        "cfp": {
            "announcement": (
                "📢 Submit your proposals for {event_name}! "
                "Deadline: {cfp_deadline}. {cfp_link} {hashtags}"
            ),
            "reminder": (
                "⏰ CFP Closing Soon for {event_name}! "
                "Deadline {cfp_deadline}. {cfp_link} {hashtags}"
            ),
            "final_call": (
                "🚨 Last call! Submit to {event_name} by {cfp_deadline}: "
                "{cfp_link} {hashtags}"
            ),
        },
        "speaker": {
            "announcement": (
                "🎤 Meet our speaker {speaker_name} {speaker_social_handle} at {event_name}! "
                "'{talk_title}' {speaker_link} {hashtags}"
            ),
            "reminder": (
                "🗓 Don't miss {speaker_name} {speaker_social_handle} on '{talk_title}' at {event_name}! "
                "{speaker_link} {hashtags}"
            ),
            "final_call": (
                "🔥 {speaker_name} {speaker_social_handle} presenting '{talk_title}' at {event_name}. "
                "Live soon! {speaker_link} {hashtags}"
            ),
        },
        "session": {
            "announcement": (
                "🗓 Coming up: '{talk_title}' by {speaker_names} {speaker_social_handles} at {event_name}. "
                "{talk_link} {hashtags}"
            ),
            "reminder": (
                "⏰ Starting soon: '{talk_title}' by {speaker_names} {speaker_social_handles} at {talk_start_time}. "
                "{talk_link} {hashtags}"
            ),
            "final_call": (
                "🔥 Starting now: '{talk_title}' in {talk_room}. {talk_link} {hashtags}"
            ),
        },
        "ticket": {
            "announcement": (
                "🎟 {ticket_name} tickets for {event_name} — {ticket_price}. "
                "Get yours: {ticket_link} {hashtags}"
            ),
            "reminder": (
                "⚡ Don't miss {ticket_name} for {event_name}! {ticket_link} {hashtags}"
            ),
            "final_call": (
                "🔥 Last chance! {ticket_name} for {event_name}. "
                "{ticket_link} {hashtags}"
            ),
        },
        "schedule": {
            "announcement": (
                "📅 Full schedule for {event_name} is live! {schedule_link} {hashtags}"
            ),
            "reminder": (
                "🗓 Check the {event_name} schedule: {schedule_link} {hashtags}"
            ),
        },
    },
    "twitter": {
        "cfp": {
            "announcement": (
                "📢 Submit your proposals for {event_name}! "
                "Deadline: {cfp_deadline}. {cfp_link} {hashtags}"
            ),
            "reminder": (
                "⏰ CFP Closing Soon for {event_name}! "
                "Deadline {cfp_deadline}. {cfp_link} {hashtags}"
            ),
            "final_call": (
                "🚨 Last call! Submit to {event_name} by {cfp_deadline}: "
                "{cfp_link} {hashtags}"
            ),
        },
        "speaker": {
            "announcement": (
                "🎤 Meet our speaker {speaker_name} {speaker_social_handle} at {event_name}! "
                "'{talk_title}' {speaker_link} {hashtags}"
            ),
            "reminder": (
                "🗓 Don't miss {speaker_name} {speaker_social_handle} on '{talk_title}' at {event_name}! "
                "{speaker_link} {hashtags}"
            ),
            "final_call": (
                "🔥 {speaker_name} {speaker_social_handle} presenting '{talk_title}' at {event_name}. "
                "Live soon! {speaker_link} {hashtags}"
            ),
        },
        "session": {
            "announcement": (
                "🗓 Coming up: '{talk_title}' by {speaker_names} {speaker_social_handles} at {event_name}. "
                "{talk_link} {hashtags}"
            ),
            "reminder": (
                "⏰ Starting soon: '{talk_title}' by {speaker_names} {speaker_social_handles} at {talk_start_time}. "
                "{talk_link} {hashtags}"
            ),
            "final_call": (
                "🔥 Starting now: '{talk_title}' in {talk_room}. {talk_link} {hashtags}"
            ),
        },
        "ticket": {
            "announcement": (
                "🎟 {ticket_name} tickets for {event_name} — {ticket_price}. "
                "Get yours: {ticket_link} {hashtags}"
            ),
            "reminder": (
                "⚡ Don't miss {ticket_name} for {event_name}! {ticket_link} {hashtags}"
            ),
            "final_call": (
                "🔥 Last chance! {ticket_name} for {event_name}. "
                "{ticket_link} {hashtags}"
            ),
        },
        "schedule": {
            "announcement": (
                "📅 Full schedule for {event_name} is live! {schedule_link} {hashtags}"
            ),
            "reminder": (
                "🗓 Check the {event_name} schedule: {schedule_link} {hashtags}"
            ),
        },
    },
    "mastodon": {
        # Mastodon allows 500 chars; templates can be slightly richer than Twitter
        "cfp": {
            "announcement": (
                "📢 Submit your proposals for {event_name}!\n"
                "Deadline: {cfp_deadline}.\nApply here: {cfp_link} {hashtags}"
            ),
            "reminder": (
                "⏰ CFP Closing Soon for {event_name}!\n"
                "Only a few days left ({cfp_deadline}): {cfp_link} {hashtags}"
            ),
            "final_call": (
                "🚨 Final Call! Submissions for {event_name} close {cfp_deadline}.\n"
                "Submit now: {cfp_link} {hashtags}"
            ),
        },
        "speaker": {
            "announcement": (
                "🎤 Speaker announcement for {event_name}!\n"
                "{speaker_name} {speaker_social_handle} will present '{talk_title}'.\n"
                "Learn more: {speaker_link}\n{hashtags}"
            ),
            "reminder": (
                "🗓 Reminder: {speaker_name} {speaker_social_handle} is presenting '{talk_title}' "
                "at {event_name}!\n"
                "Details: {speaker_link}\n{hashtags}"
            ),
            "final_call": (
                "🔥 Starting soon! Catch {speaker_name} {speaker_social_handle} presenting "
                "'{talk_title}' at {event_name}.\n"
                "{speaker_link}\n{hashtags}"
            ),
        },
        "session": {
            "announcement": (
                "🗓 Upcoming session at {event_name}:\n"
                "'{talk_title}' by {speaker_names} {speaker_social_handles}\n"
                "Room: {talk_room} | Time: {talk_start_time}\n"
                "Full info: {talk_link}\n{hashtags}"
            ),
            "reminder": (
                "⏰ Session starting soon at {event_name}:\n"
                "'{talk_title}' by {speaker_names} {speaker_social_handles} at {talk_start_time}\n"
                "{talk_link}\n{hashtags}"
            ),
            "final_call": (
                "🔥 Starting now! '{talk_title}' by {speaker_names} {speaker_social_handles} "
                "in {talk_room}.\n"
                "Join: {talk_link}\n{hashtags}"
            ),
        },
        "ticket": {
            "announcement": (
                "🎟 Tickets now available for {event_name}!\n"
                "{ticket_name} — {ticket_price}\n"
                "Register: {ticket_link}\n{hashtags}"
            ),
            "reminder": (
                "⚡ Still time to register for {event_name}!\n"
                "{ticket_name}: {ticket_link}\n{hashtags}"
            ),
            "final_call": (
                "🔥 Last chance! Grab your {ticket_name} ticket for "
                "{event_name}: {ticket_link}\n{hashtags}"
            ),
        },
        "schedule": {
            "announcement": (
                "📅 The {event_name} schedule is live!\n"
                "Browse sessions and plan your days: {schedule_link}\n{hashtags}"
            ),
            "reminder": (
                "🗓 Have you checked the {event_name} schedule?\n"
                "{schedule_link}\n{hashtags}"
            ),
        },
    },
    "telegram": {
        # Telegram supports Markdown; use bold via *text*
        "cfp": {
            "announcement": (
                "📢 *CFP Open* for *{event_name}*!\n"
                "Deadline: *{cfp_deadline}*\nSubmit: {cfp_link}\n{hashtags}"
            ),
            "reminder": (
                "⏰ *CFP Reminder* — {event_name}\n"
                "Deadline: *{cfp_deadline}*\n{cfp_link}\n{hashtags}"
            ),
            "final_call": (
                "🚨 *Final Call* — {event_name}\n"
                "Submit by *{cfp_deadline}*: {cfp_link}\n{hashtags}"
            ),
        },
        "speaker": {
            "announcement": (
                "🎤 *Speaker Spotlight* — {event_name}\n"
                "*{speaker_name}* {speaker_social_handle} will present *'{talk_title}'*\n"
                "More info: {speaker_link}\n{hashtags}"
            ),
            "reminder": (
                "🗓 *Don't miss* {speaker_name} {speaker_social_handle} presenting "
                "*'{talk_title}'* at {event_name}!\n"
                "{speaker_link}\n{hashtags}"
            ),
            "final_call": (
                "🔥 *Live soon!* {speaker_name} {speaker_social_handle} — *'{talk_title}'* at {event_name}\n"
                "{speaker_link}\n{hashtags}"
            ),
        },
        "session": {
            "announcement": (
                "🗓 *Upcoming Session* — {event_name}\n"
                "*'{talk_title}'* by {speaker_names} {speaker_social_handles}\n"
                "Room: {talk_room} | Time: {talk_start_time}\n"
                "{talk_link}\n{hashtags}"
            ),
            "reminder": (
                "⏰ *Session Starting Soon* — {event_name}\n"
                "*'{talk_title}'* by {speaker_names} {speaker_social_handles} at {talk_start_time}\n"
                "{talk_link}\n{hashtags}"
            ),
            "final_call": (
                "🔥 *Starting Now!* *'{talk_title}'* by {speaker_names} {speaker_social_handles} "
                "in {talk_room}\n"
                "Join: {talk_link}\n{hashtags}"
            ),
        },
        "ticket": {
            "announcement": (
                "🎟 *Tickets Available* — {event_name}\n"
                "*{ticket_name}* — {ticket_price}\nGet yours: {ticket_link}\n{hashtags}"
            ),
            "reminder": (
                "⚡ *Ticket Reminder* — {event_name}\n"
                "{ticket_name}: {ticket_link}\n{hashtags}"
            ),
            "final_call": (
                "🔥 *Last Chance!* {ticket_name} for {event_name}\n"
                "{ticket_link}\n{hashtags}"
            ),
        },
        "schedule": {
            "announcement": (
                "📅 *Schedule Live* — {event_name}\n"
                "Plan your days: {schedule_link}\n{hashtags}"
            ),
            "reminder": (
                "🗓 *Check the Schedule* — {event_name}\n{schedule_link}\n{hashtags}"
            ),
        },
    },
    "linkedin": {
        # LinkedIn allows long-form; use professional tone
        "cfp": {
            "announcement": (
                "We're excited to open our Call for Proposals for {event_name}! "
                "Share your expertise with our community. "
                "The submission deadline is {cfp_deadline}. "
                "Submit your proposal here: {cfp_link} {hashtags}"
            ),
            "reminder": (
                "⏰ Reminder: The CFP for {event_name} closes on {cfp_deadline}. "
                "Don't miss this opportunity to present your ideas. "
                "Submit now: {cfp_link} {hashtags}"
            ),
            "final_call": (
                "Final call! Submissions for {event_name} close on {cfp_deadline}. "
                "This is your last chance to be part of our speaker lineup. "
                "Submit here: {cfp_link} {hashtags}"
            ),
        },
        "speaker": {
            "announcement": (
                "We're thrilled to feature {speaker_name} {speaker_social_handle} at {event_name}! "
                "Join us for their talk: '{talk_title}'. "
                "Learn more about this session: {speaker_link} {hashtags}"
            ),
            "reminder": (
                "Don't miss {speaker_name} {speaker_social_handle} presenting '{talk_title}' at {event_name}. "
                "A session not to be missed! Details: {speaker_link} {hashtags}"
            ),
            "final_call": (
                "Spotlight: {speaker_name} {speaker_social_handle} will be presenting '{talk_title}' "
                "at {event_name}. "
                "Join us live! {speaker_link} {hashtags}"
            ),
        },
        "session": {
            "announcement": (
                "Mark your calendars! '{talk_title}' by {speaker_names} {speaker_social_handles} is "
                "coming up at {event_name}. "
                "Room: {talk_room} | Time: {talk_start_time}. "
                "Full details: {talk_link} {hashtags}"
            ),
            "reminder": (
                "Session starting soon: '{talk_title}' by {speaker_names} {speaker_social_handles} "
                "at {talk_start_time} in {talk_room} during {event_name}. "
                "Don't miss it: {talk_link} {hashtags}"
            ),
            "final_call": (
                "Starting now: '{talk_title}' by {speaker_names} in {talk_room}. "
                "Join the session: {talk_link} {hashtags}"
            ),
        },
        "ticket": {
            "announcement": (
                "Tickets for {event_name} are now available! "
                "Secure your {ticket_name} ticket for just {ticket_price}. "
                "Register now: {ticket_link} {hashtags}"
            ),
            "reminder": (
                "Have you registered for {event_name} yet? "
                "{ticket_name} tickets ({ticket_price}) are still available: "
                "{ticket_link} {hashtags}"
            ),
            "final_call": (
                "Last chance to register for {event_name}! "
                "Grab your {ticket_name} ticket now: {ticket_link} {hashtags}"
            ),
        },
        "schedule": {
            "announcement": (
                "The full schedule for {event_name} is now live! "
                "Explore all sessions, workshops, and keynotes. "
                "Plan your experience: {schedule_link} {hashtags}"
            ),
            "reminder": (
                "Have you checked out the {event_name} schedule? "
                "Browse all sessions and plan your agenda: {schedule_link} {hashtags}"
            ),
        },
    },
}

# ---------------------------------------------------------------------------
# Distance-based template context mapping
# ---------------------------------------------------------------------------
# Maps offset thresholds to template context keys.  For each post type,
# offsets are evaluated against these thresholds (in the type's native unit:
# days for cfp/speaker/ticket/schedule, minutes for session) to pick the
# right template wave.  The first matching threshold wins.
# ---------------------------------------------------------------------------

WAVE_THRESHOLDS = {
    "cfp": [
        (30, "announcement"),
        (3, "reminder"),
        (0, "final_call"),
    ],
    "speaker": [
        (14, "announcement"),
        (3, "reminder"),
        (0, "final_call"),
    ],
    "session": [
        (1440, "announcement"),  # 1440 min = 1 day
        (60, "reminder"),
        (0, "final_call"),
    ],
    "ticket": [
        (14, "announcement"),
        (3, "reminder"),
        (0, "final_call"),
    ],
    "schedule": [
        (7, "announcement"),
        (0, "reminder"),
    ],
}


def resolve_template_context(post_type, offset_value):
    """Return the template context key (announcement/reminder/final_call)
    based on how far out the offset is."""
    thresholds = WAVE_THRESHOLDS.get(post_type, [])
    for threshold, ctx in thresholds:
        if offset_value >= threshold:
            return ctx
    return "announcement"


# Human-readable type labels for the UI
TYPE_LABELS = {
    "cfp": "CFP",
    "speaker": "Speaker",
    "session": "Session",
    "ticket": "Ticket",
    "schedule": "Schedule",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _extract_speaker_social_info(speaker, event=None, target_platform=None):
    """
    Extract social media handles and profile links from a speaker (User or SpeakerProfile instance).
    Returns:
        social_info: dict with keys for placeholders (e.g. speaker_social_handle, speaker_twitter, etc.)
        serialized_links: list of dicts [{'network': ..., 'url': ..., 'handle': ...}]
    """
    social_info = {
        "speaker_social_handle": "",
        "speaker_social_link": "",
        "speaker_twitter": "",
        "speaker_x": "",
        "speaker_bluesky": "",
        "speaker_linkedin": "",
        "speaker_linkedin_url": "",
        "speaker_github": "",
        "speaker_mastodon": "",
        "speaker_telegram": "",
        "speaker_instagram": "",
        "speaker_website": "",
    }
    serialized_links = []

    if not speaker:
        return social_info, serialized_links

    profile = None
    if event and hasattr(speaker, "event_profile") and callable(speaker.event_profile):
        try:
            profile = speaker.event_profile(event)
        except Exception as exc:
            logger.warning("Error fetching event profile for speaker: %s", exc)
            profile = None

    if not profile and hasattr(speaker, "social_links"):
        profile = speaker

    if not profile and hasattr(speaker, "profiles"):
        try:
            profiles = list(speaker.profiles.all())
            if event:
                profiles = [
                    p
                    for p in profiles
                    if getattr(p, "event_id", None) == getattr(event, "pk", None)
                ]
            if profiles:
                profile = profiles[0]
        except Exception as exc:
            logger.warning("Error querying speaker profiles: %s", exc)
            profile = None

    raw_links = []
    if profile and hasattr(profile, "social_links"):
        try:
            raw_links = list(profile.social_links.all())
        except Exception as exc:
            logger.warning("Error fetching speaker social links: %s", exc)
            raw_links = []

    by_network = {}
    for link in raw_links:
        net = getattr(link, "network", "").lower()
        url = getattr(link, "url", "") or ""
        if not url:
            continue

        path = getattr(link, "path", "")
        if not path and "/" in url:
            cleaned_url = url.rstrip("/")
            path = cleaned_url.split("/")[-1]
            if path.startswith("@"):
                path = path[1:]

        handle = path
        if (
            net
            in (
                "twitter",
                "x",
                "bluesky",
                "bsky",
                "github",
                "linkedin",
                "mastodon",
                "telegram",
                "instagram",
            )
            and handle
        ):
            if not handle.startswith("@"):
                handle = f"@{handle}"

        item = {
            "network": net,
            "url": url,
            "handle": handle or url,
        }
        serialized_links.append(item)
        if net not in by_network:
            by_network[net] = item

    if "twitter" in by_network or "x" in by_network:
        tw = by_network.get("twitter") or by_network.get("x")
        social_info["speaker_twitter"] = tw["handle"]
        social_info["speaker_x"] = tw["handle"]
    if "bluesky" in by_network or "bsky" in by_network:
        bsky = by_network.get("bluesky") or by_network.get("bsky")
        social_info["speaker_bluesky"] = bsky["handle"]
    if "linkedin" in by_network:
        social_info["speaker_linkedin"] = by_network["linkedin"]["handle"]
        social_info["speaker_linkedin_url"] = by_network["linkedin"]["url"]
    if "github" in by_network:
        social_info["speaker_github"] = by_network["github"]["handle"]
    if "mastodon" in by_network:
        social_info["speaker_mastodon"] = by_network["mastodon"]["handle"]
    if "telegram" in by_network:
        social_info["speaker_telegram"] = by_network["telegram"]["handle"]
    if "instagram" in by_network:
        social_info["speaker_instagram"] = by_network["instagram"]["handle"]
    if "website" in by_network:
        social_info["speaker_website"] = by_network["website"]["url"]

    primary_link = ""
    primary_handle = ""

    if target_platform:
        tgt = target_platform.lower()
        if tgt in ("twitter", "x"):
            tw = by_network.get("twitter") or by_network.get("x")
            if tw:
                primary_link = tw["url"]
                primary_handle = tw["handle"]
        elif tgt in ("bluesky", "bsky"):
            bsky = by_network.get("bluesky") or by_network.get("bsky")
            if bsky:
                primary_link = bsky["url"]
                primary_handle = bsky["handle"]
        elif tgt in by_network:
            info_tgt = by_network[tgt]
            primary_link = info_tgt["url"]
            primary_handle = info_tgt["handle"]
    else:
        if "twitter" in by_network or "x" in by_network:
            tw = by_network.get("twitter") or by_network.get("x")
            primary_link = tw["url"]
            primary_handle = tw["handle"]
        elif "mastodon" in by_network:
            primary_link = by_network["mastodon"]["url"]
            primary_handle = by_network["mastodon"]["handle"]
        elif serialized_links:
            first = serialized_links[0]
            primary_link = first["url"]
            primary_handle = first["handle"]

    social_info["speaker_social_handle"] = primary_handle
    social_info["speaker_social_link"] = primary_link

    return social_info, serialized_links


def safe_format(template, **kwargs):
    """Replace {placeholders} in template; leave unknown ones as literal text.
    Strips empty parentheses (), brackets [], braces {}, or angle brackets <>
    left behind when optional placeholders resolve to empty strings.
    """

    def replace(match):
        key = match.group(1)
        if key in kwargs:
            val = kwargs[key]
            return str(val) if val is not None else ""
        return "{" + key + "}"

    res = re.sub(r"\{([a-zA-Z0-9_]+)\}", replace, template)
    res = re.sub(r"\s*[\(\[\{<]\s*[\)\]\}>]", "", res)
    res = re.sub(r"  +", " ", res)
    return res.strip()


def localize(dt, event):
    """Convert a datetime to the event's local timezone."""
    if not dt:
        return None
    tz = pytz.timezone(getattr(event, "timezone", None) or "UTC")
    if is_naive(dt):
        dt = make_aware(dt, pytz.UTC)
    return dt.astimezone(tz)


def event_absolute_url(path, request=None):
    if request:
        return request.build_absolute_uri(path)
    from django.conf import settings as django_settings

    base = getattr(django_settings, "SITE_URL", "").rstrip("/")
    return f"{base}{path}" if base else path


# ---------------------------------------------------------------------------
# Wave definitions per content type: (wave_key, wave_label, default_offset, unit)
# ---------------------------------------------------------------------------
CONTENT_TYPE_WAVES = {
    "cfp": [
        ("announcement", "Announcement", 30, "days"),
        ("reminder", "Reminder", 7, "days"),
        ("final_call", "Final Call", 1, "days"),
    ],
    "speaker": [
        ("announcement", "Announcement", 14, "days"),
        ("reminder", "Reminder", 3, "days"),
        ("final_call", "Final Call", 1, "days"),
    ],
    "session": [
        ("announcement", "Day Before", 1440, "min"),
        ("reminder", "Hour Before", 60, "min"),
        ("final_call", "Starting Soon", 15, "min"),
    ],
    "ticket": [
        ("announcement", "Ticket Launch", 14, "days"),
        ("reminder", "Reminder", 3, "days"),
        ("final_call", "Last Chance", 1, "days"),
    ],
    "schedule": [
        ("announcement", "Schedule Release", 7, "days"),
        ("reminder", "Schedule Reminder", 2, "days"),
    ],
}


def _get_custom_waves(event, key):
    """Return list of organizer-created custom waves for content type `key`."""
    import json

    raw = event.settings.get(f"socialmedia_{key}_custom_waves")
    if not raw:
        return []
    if isinstance(raw, list):
        return raw
    try:
        data = json.loads(raw)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _get_template(event, key, context="announcement", offset_value=None):
    """Return saved custom template or fall back to baked-in contextual default.

    Cascade:
    1. Custom wave match: template specified on organizer's custom wave
    2. Per-wave generic custom override: socialmedia_{key}_{context}_template
    3. Universal generic custom template: socialmedia_{key}_template
    4. Baked-in contextual default: DEFAULT_TEMPLATES[key][context]
    """
    if offset_value is not None:
        for cw in _get_custom_waves(event, key):
            if cw.get("enabled", True):
                try:
                    if int(cw.get("offset")) == int(offset_value) and cw.get(
                        "template"
                    ):
                        return cw.get("template")
                except (ValueError, TypeError):
                    pass

    # 2. Per-wave generic custom override
    custom_wave = event.settings.get(f"socialmedia_{key}_{context}_template")
    if custom_wave:
        return custom_wave

    # 3. Universal generic custom template
    custom = event.settings.get(f"socialmedia_{key}_template")
    if custom:
        return custom

    # 4. Baked-in contextual default
    tpl = DEFAULT_TEMPLATES.get(key, {})
    if isinstance(tpl, dict):
        return tpl.get(context) or tpl.get("announcement") or list(tpl.values())[0]
    return tpl


def _get_platform_template(
    event, key, platform, context="announcement", offset_value=None
):
    """Return a platform-specific template, cascading through:
    1. Custom wave platform override: platform copy on organizer's custom wave
    2. Per-platform per-wave custom override: socialmedia_{platform}_{key}_{context}_template
    3. Per-platform generic custom override: socialmedia_{platform}_{key}_template
    4. Per-wave generic custom override: socialmedia_{key}_{context}_template
    5. Universal generic custom template: socialmedia_{key}_template
    6. Baked-in platform-specific wave default: PLATFORM_DEFAULT_TEMPLATES[platform][key][context]
    7. Baked-in generic default template: DEFAULT_TEMPLATES[key][context]
    """
    if offset_value is not None:
        for cw in _get_custom_waves(event, key):
            if cw.get("enabled", True):
                try:
                    if int(cw.get("offset")) == int(offset_value):
                        plat_templates = cw.get("platforms", {})
                        if plat_templates.get(platform):
                            return plat_templates[platform]
                        if cw.get("template"):
                            return cw.get("template")
                except (ValueError, TypeError):
                    pass

    # 2. Per-platform per-wave custom override
    custom_plat_wave = event.settings.get(
        f"socialmedia_{platform}_{key}_{context}_template"
    )
    if custom_plat_wave:
        return custom_plat_wave

    # 3. Per-platform generic custom override
    custom_plat = event.settings.get(f"socialmedia_{platform}_{key}_template")
    if custom_plat:
        return custom_plat

    # 4. Per-wave generic custom override
    custom_wave = event.settings.get(f"socialmedia_{key}_{context}_template")
    if custom_wave:
        return custom_wave

    # 5. Universal generic custom template
    custom_gen = event.settings.get(f"socialmedia_{key}_template")
    if custom_gen:
        return custom_gen

    # 6. Baked-in platform-specific default
    plat_tpls = PLATFORM_DEFAULT_TEMPLATES.get(platform, {})
    plat_tpl = plat_tpls.get(key, {})
    if isinstance(plat_tpl, dict):
        result = plat_tpl.get(context) or plat_tpl.get("announcement")
        if result:
            return result

    # 7. Fall back to generic default
    return _get_template(event, key, context, offset_value=offset_value)


def _get_template_for_offset(event, key, offset_value):
    """Return the template matching the wave for this offset."""
    for cw in _get_custom_waves(event, key):
        if cw.get("enabled", True):
            try:
                if int(cw.get("offset")) == int(offset_value):
                    ctx_name = str(
                        cw.get("id") or cw.get("name") or cw.get("label") or "custom"
                    )[:50]
                    return cw.get("template") or _get_template(
                        event, key, "announcement"
                    ), ctx_name
            except (ValueError, TypeError):
                pass
    context = resolve_template_context(key, offset_value)
    return _get_template(event, key, context, offset_value=offset_value), context


def _get_offset(event, key, default):
    offsets = _get_offsets(event, key, default)
    return offsets[0] if offsets else default


def _get_wave_configs(event, key, default):
    """Return list of (offset, template_context, custom_wave_obj) for content type `key`.

    Checks wave-level settings and custom waves first:
    If any wave toggle exists or custom waves are configured, it collects
    (offset, wave_key, None) or (offset, custom_name, cw).
    Otherwise falls back to comma-separated socialmedia_{key}_offset and derives context via resolve_template_context.
    """
    waves = CONTENT_TYPE_WAVES.get(key)
    custom_waves = _get_custom_waves(event, key)

    if waves or custom_waves:
        has_wave_config = any(
            event.settings.get(f"socialmedia_{key}_{wkey}_enabled") is not None
            for wkey, _, _, _ in (waves or [])
        ) or bool(custom_waves)
        if has_wave_config:
            configs = []
            for wkey, _, def_off, _ in waves or []:
                is_enabled = event.settings.get(
                    f"socialmedia_{key}_{wkey}_enabled", default=True, as_type=bool
                )
                if is_enabled:
                    off_val = event.settings.get(
                        f"socialmedia_{key}_{wkey}_offset", default=def_off, as_type=int
                    )
                    configs.append((off_val, wkey, None))

            # Include enabled custom waves
            for cw in custom_waves:
                if cw.get("enabled", True) and cw.get("offset") is not None:
                    try:
                        off_val = int(cw["offset"])
                        ctx_name = str(
                            cw.get("id")
                            or cw.get("name")
                            or cw.get("label")
                            or "custom"
                        )[:50]
                        configs.append((off_val, ctx_name, cw))
                    except (ValueError, TypeError):
                        pass

            if configs:
                configs.sort(key=lambda item: item[0], reverse=True)
                return configs
            return []

    raw = event.settings.get(f"socialmedia_{key}_offset")
    if raw is None or raw == "":
        legacy_offsets = [default]
    elif isinstance(raw, int):
        legacy_offsets = [raw]
    elif isinstance(raw, float):
        legacy_offsets = [int(raw)]
    else:
        val_str = str(raw).strip()
        if not val_str:
            legacy_offsets = [default]
        else:
            legacy_offsets = []
            for part in val_str.split(","):
                part = part.strip()
                if not part:
                    continue
                try:
                    if "." in part:
                        legacy_offsets.append(int(float(part)))
                    else:
                        legacy_offsets.append(int(part))
                except (ValueError, TypeError):
                    continue
            if not legacy_offsets:
                legacy_offsets = [default]

    return [
        (off, resolve_template_context(key, off), None)
        for off in sorted(set(legacy_offsets), reverse=True)
    ]


def _get_offsets(event, key, default):
    """Return list of active offset integers for content type `key`."""
    configs = _get_wave_configs(event, key, default)
    return [c[0] for c in configs]


# ---------------------------------------------------------------------------
# Core: build the list of posts from live DB data
# ---------------------------------------------------------------------------


def build_posts(event, request=None):
    """
    Return a list of post dicts built from the event's live DB data.
    Each dict has: type, type_label, post_date, post_time, post_text.
    When at least one platform is enabled, each content item generates one
    draft per enabled platform (with a 'platform' and 'platform_label' key).
    If no platforms are enabled the function falls back to the original
    platform-agnostic behaviour (one generic draft per content item).
    The list is sorted chronologically.
    """
    hashtags = event.settings.get("socialmedia_default_hashtags", "")
    event_link_override = event.settings.get("socialmedia_event_link")
    event_link = event_link_override or event_absolute_url(event.urls.base, request)

    # Determine which platforms are enabled
    enabled_platforms = [
        p
        for p in PLATFORMS
        if event.settings.get(f"socialmedia_{p}_enabled", False, as_type=bool)
    ]
    # Fall back to generic (no platform tagging) when none are configured
    use_platforms = bool(enabled_platforms)

    posts = []

    # ---- CFP announcement ------------------------------------------------
    cfp_enabled = event.settings.get("socialmedia_cfp_enabled", True, as_type=bool)
    cfp = getattr(event, "cfp", None)
    if cfp_enabled and cfp and cfp.deadline:
        cfp_waves = _get_wave_configs(event, "cfp", 7)
        deadline_str = localize(cfp.deadline, event).strftime("%B %-d, %Y")
        cfp_url = event_absolute_url(cfp.urls.public, request)
        ref_date = localize(cfp.deadline, event).strftime("%Y-%m-%d")
        for cfp_off, template_ctx, cw_obj in cfp_waves:
            if cw_obj and cw_obj.get("template"):
                text = cw_obj["template"]
            else:
                text = _get_template(event, "cfp", template_ctx, offset_value=cfp_off)
            trigger = localize(cfp.deadline - timedelta(days=cfp_off), event)
            base_id = "cfp"
            platform_iter = enabled_platforms if use_platforms else [None]
            for platform in platform_iter:
                if platform:
                    if cw_obj and cw_obj.get("platforms", {}).get(platform):
                        text_formatted = cw_obj["platforms"][platform]
                    else:
                        text_formatted = _get_platform_template(
                            event, "cfp", platform, template_ctx, offset_value=cfp_off
                        )
                else:
                    text_formatted = text
                text_formatted = safe_format(
                    text_formatted,
                    event_name=str(event.name),
                    cfp_deadline=deadline_str,
                    cfp_link=cfp_url,
                    hashtags=hashtags,
                )
                post_id = f"{base_id}_{platform}" if platform else base_id
                posts.append(
                    {
                        "id": post_id,
                        "type": "cfp",
                        "type_label": TYPE_LABELS["cfp"],
                        "platform": platform,
                        "platform_label": PLATFORMS.get(platform, "")
                        if platform
                        else "",
                        "post_date": trigger.strftime("%Y-%m-%d"),
                        "post_time": trigger.strftime("%H:%M"),
                        "post_text": text_formatted,
                        "default_text": text_formatted,
                        "reference_date": ref_date,
                        "original_post_date": trigger.strftime("%Y-%m-%d"),
                        "original_post_time": trigger.strftime("%H:%M"),
                        "event_schedule_display": "N/A",
                        "is_schedule_associated": False,
                        "offset_days": cfp_off,
                        "template_context": template_ctx,
                    }
                )

    # ---- Schedule release ------------------------------------------------
    schedule_enabled = event.settings.get(
        "socialmedia_schedule_enabled", True, as_type=bool
    )
    if schedule_enabled and getattr(event, "date_from", None):
        sched_waves = _get_wave_configs(event, "schedule", 2)
        schedule_url = event_absolute_url(event.urls.schedule, request)
        ref_date = localize(event.date_from, event).strftime("%Y-%m-%d")
        for sched_off, template_ctx, cw_obj in sched_waves:
            if cw_obj and cw_obj.get("template"):
                text = cw_obj["template"]
            else:
                text = _get_template(
                    event, "schedule", template_ctx, offset_value=sched_off
                )
            trigger = localize(event.date_from - timedelta(days=sched_off), event)
            base_id = "schedule"
            platform_iter = enabled_platforms if use_platforms else [None]
            for platform in platform_iter:
                if platform:
                    if cw_obj and cw_obj.get("platforms", {}).get(platform):
                        text_formatted = cw_obj["platforms"][platform]
                    else:
                        text_formatted = _get_platform_template(
                            event,
                            "schedule",
                            platform,
                            template_ctx,
                            offset_value=sched_off,
                        )
                else:
                    text_formatted = text
                text_formatted = safe_format(
                    text_formatted,
                    event_name=str(event.name),
                    schedule_link=schedule_url,
                    hashtags=hashtags,
                )
                post_id = f"{base_id}_{platform}" if platform else base_id
                posts.append(
                    {
                        "id": post_id,
                        "type": "schedule",
                        "type_label": TYPE_LABELS["schedule"],
                        "platform": platform,
                        "platform_label": PLATFORMS.get(platform, "")
                        if platform
                        else "",
                        "post_date": trigger.strftime("%Y-%m-%d"),
                        "post_time": trigger.strftime("%H:%M"),
                        "post_text": text_formatted,
                        "default_text": text_formatted,
                        "reference_date": ref_date,
                        "original_post_date": trigger.strftime("%Y-%m-%d"),
                        "original_post_time": trigger.strftime("%H:%M"),
                        "event_schedule_display": "N/A",
                        "is_schedule_associated": False,
                        "offset_days": sched_off,
                        "template_context": template_ctx,
                    }
                )

    # ---- Ticket announcements --------------------------------------------
    ticket_enabled = event.settings.get(
        "socialmedia_ticket_enabled", True, as_type=bool
    )
    if ticket_enabled and getattr(event, "date_from", None):
        tkt_waves = _get_wave_configs(event, "ticket", 5)
        try:
            active_tickets = list(
                event.products.filter(
                    Q(category__isnull=True, hide_without_voucher=False)
                    | Q(category__is_addon=False),
                    active=True,
                )[:5]
            )
        except Exception as exc:
            logger.warning("Error querying active tickets: %s", exc)
            active_tickets = []
        for ticket in active_tickets:
            price_str = (
                f"{ticket.default_price} {event.currency}"
                if ticket.default_price
                else "Free"
            )
            ref_date = localize(event.date_from, event).strftime("%Y-%m-%d")
            for tkt_off, template_ctx, cw_obj in tkt_waves:
                if cw_obj and cw_obj.get("template"):
                    text = cw_obj["template"]
                else:
                    text = _get_template(
                        event, "ticket", template_ctx, offset_value=tkt_off
                    )
                trigger = localize(event.date_from - timedelta(days=tkt_off), event)
                base_id = f"ticket_{ticket.pk}"
                platform_iter = enabled_platforms if use_platforms else [None]
                for platform in platform_iter:
                    if platform:
                        if cw_obj and cw_obj.get("platforms", {}).get(platform):
                            text_formatted = cw_obj["platforms"][platform]
                        else:
                            text_formatted = _get_platform_template(
                                event,
                                "ticket",
                                platform,
                                template_ctx,
                                offset_value=tkt_off,
                            )
                    else:
                        text_formatted = text
                    text_formatted = safe_format(
                        text_formatted,
                        event_name=str(event.name),
                        ticket_name=str(ticket.name),
                        ticket_price=price_str,
                        ticket_link=event_link,
                        hashtags=hashtags,
                    )
                    post_id = f"{base_id}_{platform}" if platform else base_id
                    posts.append(
                        {
                            "id": post_id,
                            "type": "ticket",
                            "type_label": TYPE_LABELS["ticket"],
                            "platform": platform,
                            "platform_label": PLATFORMS.get(platform, "")
                            if platform
                            else "",
                            "post_date": trigger.strftime("%Y-%m-%d"),
                            "post_time": trigger.strftime("%H:%M"),
                            "post_text": text_formatted,
                            "default_text": text_formatted,
                            "reference_date": ref_date,
                            "original_post_date": trigger.strftime("%Y-%m-%d"),
                            "original_post_time": trigger.strftime("%H:%M"),
                            "event_schedule_display": "N/A",
                            "is_schedule_associated": False,
                            "offset_days": tkt_off,
                            "template_context": template_ctx,
                        }
                    )

    # ---- Speaker & Session announcements ---------------------------------
    speaker_enabled = event.settings.get(
        "socialmedia_speaker_enabled", True, as_type=bool
    )
    session_enabled = event.settings.get(
        "socialmedia_session_enabled", True, as_type=bool
    )

    if speaker_enabled or session_enabled:
        submissions_mgr = getattr(event, "submissions", None)
        if submissions_mgr:
            filters = {}
            if SubmissionStates:
                filters["state"] = SubmissionStates.CONFIRMED
            confirmed_subs = list(
                submissions_mgr.filter(**filters).prefetch_related(
                    "speakers", "speakers__profiles", "speakers__profiles__social_links"
                )
            )

            schedule = getattr(event, "current_schedule", None)
            talks_by_sub = {}
            if schedule:
                talk_qs = schedule.talks.filter(
                    submission__in=confirmed_subs
                ).select_related("submission", "room")
                for talk in talk_qs:
                    talks_by_sub[talk.submission_id] = talk

            spk_waves = _get_wave_configs(event, "speaker", 3)
            sess_waves = _get_wave_configs(event, "session", 30)  # minutes

            seen_speaker_offsets = set()

            for sub in confirmed_subs:
                talk = talks_by_sub.get(sub.pk)
                talk_start = talk.start if talk else None

                if talk_start:
                    base_time = talk_start
                    sched_display = localize(talk_start, event).strftime(
                        "%Y-%m-%d %H:%M"
                    )
                else:
                    base_time = getattr(event, "date_from", None)
                    sched_display = "Unscheduled"

                # Speaker post
                if speaker_enabled:
                    for spk_off, template_ctx, cw_obj in spk_waves:
                        trigger = localize(base_time - timedelta(days=spk_off), event)
                        for speaker in sub.speakers.all():
                            if (
                                speaker.pk,
                                spk_off,
                                template_ctx,
                            ) in seen_speaker_offsets:
                                continue
                            seen_speaker_offsets.add(
                                (speaker.pk, spk_off, template_ctx)
                            )
                            if speaker.code:
                                spk_url = event_absolute_url(
                                    f"{event.urls.base}speakers/{speaker.code}/",
                                    request,
                                )
                            else:
                                spk_url = event_link
                            # Retrieve the speaker's avatar URL
                            media_url = (
                                speaker.get_avatar_url(event=event)
                                if hasattr(speaker, "get_avatar_url")
                                else ""
                            )

                            if cw_obj and cw_obj.get("template"):
                                text = cw_obj["template"]
                            else:
                                text = _get_template(
                                    event, "speaker", template_ctx, offset_value=spk_off
                                )
                            ref_date = (
                                localize(base_time, event).strftime("%Y-%m-%d")
                                if base_time
                                else None
                            )
                            talk_pk = talk.pk if talk else sub.pk
                            base_id = f"speaker_{speaker.pk}_{talk_pk}"
                            platform_iter = (
                                enabled_platforms if use_platforms else [None]
                            )
                            for platform in platform_iter:
                                spk_social_info, spk_social_links = (
                                    _extract_speaker_social_info(
                                        speaker, event=event, target_platform=platform
                                    )
                                )
                                if platform:
                                    if cw_obj and cw_obj.get("platforms", {}).get(
                                        platform
                                    ):
                                        text_formatted = cw_obj["platforms"][platform]
                                    else:
                                        text_formatted = _get_platform_template(
                                            event,
                                            "speaker",
                                            platform,
                                            template_ctx,
                                            offset_value=spk_off,
                                        )
                                else:
                                    text_formatted = text

                                format_kwargs = {
                                    "event_name": str(event.name),
                                    "speaker_name": speaker.get_display_name(),
                                    "speaker_link": spk_url,
                                    "talk_title": sub.title,
                                    "hashtags": hashtags,
                                }
                                format_kwargs.update(spk_social_info)

                                text_formatted = safe_format(
                                    text_formatted, **format_kwargs
                                )
                                post_id = (
                                    f"{base_id}_{platform}" if platform else base_id
                                )
                                posts.append(
                                    {
                                        "id": post_id,
                                        "type": "speaker",
                                        "type_label": TYPE_LABELS["speaker"],
                                        "platform": platform,
                                        "platform_label": PLATFORMS.get(platform, "")
                                        if platform
                                        else "",
                                        "post_date": trigger.strftime("%Y-%m-%d"),
                                        "post_time": trigger.strftime("%H:%M"),
                                        "post_text": text_formatted,
                                        "default_text": text_formatted,
                                        "media_url": media_url,
                                        "reference_date": ref_date,
                                        "original_post_date": trigger.strftime(
                                            "%Y-%m-%d"
                                        ),
                                        "original_post_time": trigger.strftime("%H:%M"),
                                        "event_schedule_display": sched_display,
                                        "is_schedule_associated": True,
                                        "offset_days": spk_off,
                                        "template_context": template_ctx,
                                        "speaker_social_links": spk_social_links,
                                        "speaker_social_handle": spk_social_info.get(
                                            "speaker_social_handle", ""
                                        ),
                                        "speaker_social_url": spk_social_info.get(
                                            "speaker_social_link", ""
                                        ),
                                    }
                                )

                # Session post
                if session_enabled and talk_start:
                    sub_speakers = list(sub.speakers.all())
                    names = ", ".join(s.get_display_name() for s in sub_speakers)

                    room = talk.room.name if (talk and talk.room) else "TBA"
                    if sub.code:
                        talk_url = event_absolute_url(
                            f"{event.urls.base}talk/{sub.code}/", request
                        )
                    else:
                        talk_url = event_link
                    ref_date = localize(talk_start, event).strftime("%Y-%m-%d")
                    talk_pk = talk.pk if talk else sub.pk
                    for sess_off, template_ctx, cw_obj in sess_waves:
                        if talk_start:
                            trigger = localize(
                                talk_start - timedelta(minutes=sess_off), event
                            )
                        else:
                            trigger = localize(base_time - timedelta(days=1), event)
                        if cw_obj and cw_obj.get("template"):
                            text = cw_obj["template"]
                        else:
                            text = _get_template(
                                event, "session", template_ctx, offset_value=sess_off
                            )
                        base_id = f"session_{talk_pk}"
                        platform_iter = enabled_platforms if use_platforms else [None]
                        for platform in platform_iter:
                            sess_social_links = []
                            sess_handles = []
                            for spk in sub_speakers:
                                s_info, s_links = _extract_speaker_social_info(
                                    spk, event=event, target_platform=platform
                                )
                                if s_info.get("speaker_social_handle"):
                                    sess_handles.append(s_info["speaker_social_handle"])
                                sess_social_links.extend(s_links)

                            speaker_handles_str = ", ".join(sess_handles)

                            if platform:
                                if cw_obj and cw_obj.get("platforms", {}).get(platform):
                                    text_formatted = cw_obj["platforms"][platform]
                                else:
                                    text_formatted = _get_platform_template(
                                        event,
                                        "session",
                                        platform,
                                        template_ctx,
                                        offset_value=sess_off,
                                    )
                            else:
                                text_formatted = text

                            format_kwargs = {
                                "event_name": str(event.name),
                                "talk_title": sub.title,
                                "talk_room": room,
                                "talk_start_time": (
                                    localize(talk_start, event).strftime("%H:%M")
                                    if talk_start
                                    else "TBA"
                                ),
                                "speaker_names": names,
                                "speaker_social_handles": speaker_handles_str,
                                "speaker_handles": speaker_handles_str,
                                "talk_link": talk_url,
                                "hashtags": hashtags,
                            }

                            text_formatted = safe_format(
                                text_formatted, **format_kwargs
                            )
                            post_id = f"{base_id}_{platform}" if platform else base_id
                            posts.append(
                                {
                                    "id": post_id,
                                    "type": "session",
                                    "type_label": TYPE_LABELS["session"],
                                    "platform": platform,
                                    "platform_label": PLATFORMS.get(platform, "")
                                    if platform
                                    else "",
                                    "post_date": trigger.strftime("%Y-%m-%d"),
                                    "post_time": trigger.strftime("%H:%M"),
                                    "post_text": text_formatted,
                                    "default_text": text_formatted,
                                    "reference_date": ref_date,
                                    "original_post_date": trigger.strftime("%Y-%m-%d"),
                                    "original_post_time": trigger.strftime("%H:%M"),
                                    "event_schedule_display": sched_display,
                                    "is_schedule_associated": True,
                                    "offset_days": sess_off,
                                    "template_context": template_ctx,
                                    "speaker_social_links": sess_social_links,
                                    "speaker_social_handles": speaker_handles_str,
                                }
                            )

    # Sort chronologically
    posts.sort(key=lambda p: (p["post_date"], p["post_time"]))
    return posts


def sync_posts_to_db(event, request=None):
    """Sync built posts into SocialMediaPost database records."""
    from datetime import datetime

    from .models import SocialMediaPost, SocialMediaPostStatus

    posts = build_posts(event, request)
    tz = pytz.timezone(getattr(event, "timezone", None) or "UTC")

    generated_keys = set()
    for p in posts:
        generated_keys.add((str(p["id"]), p.get("offset_days", 0)))
        dt_str = f"{p['post_date']} {p['post_time']}"
        try:
            naive_dt = datetime.strptime(dt_str, "%Y-%m-%d %H:%M")
            scheduled_at = tz.localize(naive_dt)
        except Exception as exc:
            logger.warning("Error parsing datetime string '%s': %s", dt_str, exc)
            continue

        now_dt = timezone.now()
        initial_status = (
            SocialMediaPostStatus.DRAFT
            if scheduled_at < now_dt
            else SocialMediaPostStatus.SCHEDULED
        )
        offset_val = p.get("offset_days", 0)
        db_post, created = SocialMediaPost.objects.get_or_create(
            event=event,
            post_type=p["type"],
            entity_id=str(p["id"]),
            offset_days=offset_val,
            defaults={
                "scheduled_at": scheduled_at,
                "post_text": p["post_text"],
                "media_url": p.get("media_url"),
                "template_context": p.get("template_context", "announcement"),
                "status": initial_status,
            },
        )
        has_published_content = db_post.status == SocialMediaPostStatus.PUBLISHED or (
            db_post.status == SocialMediaPostStatus.FAILED
            and (db_post.error_message or "").startswith("Published to (")
        )
        if not created and not db_post.is_pinned and not has_published_content:
            db_post.scheduled_at = scheduled_at
            db_post.post_text = p["post_text"]
            if "media_url" in p and p["media_url"] is not None:
                db_post.media_url = p["media_url"]
            db_post.template_context = p.get("template_context", "announcement")
            if (
                db_post.status == SocialMediaPostStatus.SCHEDULED
                and scheduled_at < now_dt
            ):
                db_post.status = SocialMediaPostStatus.DRAFT
            elif (
                db_post.status == SocialMediaPostStatus.DRAFT and scheduled_at >= now_dt
            ):
                db_post.status = SocialMediaPostStatus.SCHEDULED
            db_post.save()

    # Clean up obsolete non-pinned, non-custom posts that are no longer generated.
    # A post is obsolete when its (entity_id, offset_days) pair is no longer in the
    # generated set (e.g. an offset was removed from settings, or a talk was removed).
    for db_post in SocialMediaPost.objects.filter(
        event=event,
        is_pinned=False,
        status__in=[
            SocialMediaPostStatus.DRAFT,
            SocialMediaPostStatus.SCHEDULED,
            SocialMediaPostStatus.EXCLUDED,
        ],
    ).exclude(post_type="custom"):
        if (db_post.entity_id, db_post.offset_days) not in generated_keys:
            db_post.delete()

    return posts


# ---------------------------------------------------------------------------
# CSV writer: receives the final post list from the frontend
# ---------------------------------------------------------------------------


def generate_csv_from_posts(posts, format="generic"):
    """
    Accept a list of post dicts (already edited/filtered by the user in the UI)
    and return a CSV string ready for import into social media scheduling tools,
    formatted according to the selected format preset.
    Only rows where enabled=True are included.
    """
    output = io.StringIO()
    writer = csv.writer(output)

    if format == "postiz":
        writer.writerow(["content", "date", "time", "media"])
        for post in posts:
            if post.get("enabled", True):
                writer.writerow(
                    [
                        post.get("post_text", ""),
                        post.get("post_date", ""),
                        post.get("post_time", ""),
                        post.get("media_url", ""),
                    ]
                )
    elif format == "buffer":
        writer.writerow(["text", "scheduled_at", "link", "image"])
        for post in posts:
            if post.get("enabled", True):
                # Buffer expects date and time combined (e.g., "YYYY-MM-DD HH:MM")
                date = post.get("post_date", "")
                time = post.get("post_time", "")
                scheduled_at = (
                    f"{date} {time}".strip() if date and time else (date or time)
                )
                writer.writerow(
                    [
                        post.get("post_text", ""),
                        scheduled_at,
                        "",  # link placeholder
                        post.get("media_url", ""),
                    ]
                )
    elif format == "hootsuite":
        writer.writerow(["date", "time", "text", "link"])
        for post in posts:
            if post.get("enabled", True):
                writer.writerow(
                    [
                        post.get("post_date", ""),
                        post.get("post_time", ""),
                        post.get("post_text", ""),
                        post.get("media_url", ""),  # link maps to media_url
                    ]
                )
    else:  # generic
        writer.writerow(["post_date", "post_time", "post_text", "media_url"])
        for post in posts:
            if post.get("enabled", True):
                writer.writerow(
                    [
                        post.get("post_date", ""),
                        post.get("post_time", ""),
                        post.get("post_text", ""),
                        post.get("media_url", ""),
                    ]
                )

    return output.getvalue()
