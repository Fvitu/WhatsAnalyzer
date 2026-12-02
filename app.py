from flask import (
    Flask,
    render_template,
    request,
    flash,
    jsonify,
)
from flask_wtf.csrf import CSRFProtect, CSRFError
from config import config, Config
import os
import logging
import gzip
import time
from whatsapp_statistics import (
    analyze_messages,
    parse_chat_stream,
)
import json
from utils import FileValidator


def setup_logging(app):
    log_level = logging.ERROR

    simple_formatter = logging.Formatter(
        "[%(asctime)s] %(levelname)s: %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
    )

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(simple_formatter)
    console_handler.setLevel(log_level)

    app.logger.handlers = []
    app.logger.addHandler(console_handler)
    app.logger.setLevel(log_level)


logger = logging.getLogger("app")

env = os.getenv("FLASK_ENV", "development")
config_class = config.get(env, Config)

app = Flask(__name__)
app.config.from_object(config_class)

setup_logging(app)

try:
    config_class.validate_required_settings()
except ValueError as e:
    logger.error(f"Configuration error: {e}")
    raise

config_class.enforce_security(app)

csrf = CSRFProtect(app)

file_validator = FileValidator(
    allowed_extensions=app.config.get("ALLOWED_EXTENSIONS", {"txt"}),
    max_size_bytes=app.config.get("MAX_CONTENT_LENGTH", 10 * 1024 * 1024),
)


def _merge_csp_sources(defaults, env_key):
    sources = list(defaults)
    extras = os.getenv(env_key, "").split()
    for source in extras:
        if source and source not in sources:
            sources.append(source)
    return sources


def _embed_mode_enabled():
    explicit = os.getenv("ALLOW_IFRAME_EMBED", "false").lower() in {
        "1",
        "true",
        "yes",
    }
    on_hf_spaces = bool(os.getenv("SPACE_ID") or os.getenv("HF_SPACE_ID"))
    return explicit or on_hf_spaces


def _build_content_security_policy():
    script_sources = _merge_csp_sources(
        [
            "'self'",
            "'unsafe-inline'",
            "https://cdn.jsdelivr.net",
        ],
        "CSP_EXTRA_SCRIPT_SRC",
    )
    style_sources = _merge_csp_sources(
        [
            "'self'",
            "'unsafe-inline'",
            "https://cdn.jsdelivr.net",
            "https://fonts.googleapis.com",
        ],
        "CSP_EXTRA_STYLE_SRC",
    )
    font_sources = _merge_csp_sources(
        [
            "'self'",
            "https://cdn.jsdelivr.net",
            "https://fonts.gstatic.com",
            "data:",
        ],
        "CSP_EXTRA_FONT_SRC",
    )
    img_sources = _merge_csp_sources(["'self'", "data:"], "CSP_EXTRA_IMG_SRC")
    connect_sources = _merge_csp_sources(
        ["'self'", "https://cdn.jsdelivr.net"], "CSP_EXTRA_CONNECT_SRC"
    )

    frame_ancestors = (
        _merge_csp_sources(["https://huggingface.co"], "CSP_EXTRA_FRAME_ANCESTORS")
        if _embed_mode_enabled()
        else ["'none'"]
    )

    directives = {
        "default-src": ["'self'"],
        "script-src": script_sources,
        "style-src": style_sources,
        "font-src": font_sources,
        "img-src": img_sources,
        "connect-src": connect_sources,
        "form-action": ["'self'"],
        "base-uri": ["'self'"],
        "frame-ancestors": frame_ancestors,
        "object-src": ["'none'"],
    }

    return "; ".join(
        f"{directive} {' '.join(sources)}" for directive, sources in directives.items()
    )


UPLOAD_FOLDER = os.path.join(app.instance_path, "uploads")
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER

os.makedirs(UPLOAD_FOLDER, exist_ok=True)

SECURITY_HEADERS = {
    "Content-Security-Policy": _build_content_security_policy(),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": os.getenv("REFERRER_POLICY", "strict-origin-when-cross-origin"),
    "X-XSS-Protection": "1; mode=block",
    "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
}

if not _embed_mode_enabled():
    SECURITY_HEADERS["X-Frame-Options"] = "DENY"


@app.after_request
def apply_security_headers(response):
    for header, value in SECURITY_HEADERS.items():
        response.headers.setdefault(header, value)
    if app.config.get("SESSION_COOKIE_SECURE"):
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=63072000; includeSubDomains"
        )
    if request.path.startswith("/static/") and response.status_code == 200:
        response.headers.setdefault("Cache-Control", "public, max-age=86400")
    if (
        response.status_code == 200
        and not response.direct_passthrough
        and "Content-Encoding" not in response.headers
        and "gzip" in request.headers.get("Accept-Encoding", "").lower()
    ):
        mimetype = response.mimetype or ""
        if mimetype.startswith(("text/", "application/json", "application/javascript")):
            data = response.get_data()
            if len(data) > 1024:
                compressed = gzip.compress(data, compresslevel=6)
                if len(compressed) < len(data):
                    response.set_data(compressed)
                    response.headers["Content-Encoding"] = "gzip"
                    response.headers["Content-Length"] = str(len(compressed))
                    response.headers.add("Vary", "Accept-Encoding")
    return response


@app.route("/health")
def health():
    return jsonify({"status": "ok"}), 200


@app.route("/", methods=["GET", "POST"])
def index():
    try:
        analysis_data = None

        if request.method == "POST":
            if "chatFile" not in request.files:
                flash("File not found in the request", "error")
                return render_template("dashboard.html", stats_json="null")

            file = request.files["chatFile"]

            is_valid, error_message, metadata = file_validator.validate_file(file)

            if not is_valid:
                flash(error_message, "error")
                return render_template("dashboard.html", stats_json="null")

            try:
                start_time = time.time()

                raw_bytes = file.stream.read()
                if not raw_bytes:
                    flash("The file is empty", "error")
                    return render_template("dashboard.html", stats_json="null")

                try:
                    text_content = raw_bytes.decode("utf-8")
                except UnicodeDecodeError:
                    text_content = raw_bytes.decode("latin-1")

                messages = parse_chat_stream(text_content.splitlines())

                if not messages:
                    flash("No valid WhatsApp messages found in the file", "warning")
                    return render_template("dashboard.html", stats_json="null")

                stats = analyze_messages(messages)
                analysis_data = stats

                processing_time = time.time() - start_time

                flash(
                    f"Analysis completed! Processed {len(messages)} messages in {processing_time:.2f}s. "
                )

            except ValueError as ve:
                flash(f"Invalid file format: {str(ve)}", "error")
            except UnicodeDecodeError:
                flash(
                    "Unable to read file. Please ensure it's a text file with UTF-8 or Latin-1 encoding",
                    "error",
                )
            except Exception as e:
                flash(f"Error processing the file: {str(e)}", "error")

        stats_json = (
            json.dumps(analysis_data, ensure_ascii=False, separators=(",", ":"))
            if analysis_data
            else "null"
        )

        return render_template("dashboard.html", stats_json=stats_json)

    except Exception as e:
        flash("An unexpected error occurred. Please try again.", "error")
        return render_template("error.html", error=str(e))


@app.errorhandler(401)
def status_401(error):
    return render_template("dashboard.html", stats_json="null")


@app.errorhandler(404)
def status_404(error):
    return "<h1>Page not found.</h1>"


@app.errorhandler(413)
def request_entity_too_large(error):
    max_mb = app.config.get("MAX_CONTENT_LENGTH", 0) / (1024 * 1024)
    flash(f"File too large. Maximum size allowed: {max_mb:.1f}MB", "error")
    return render_template("dashboard.html", stats_json="null")


@app.errorhandler(CSRFError)
def handle_csrf_error(error):
    app.logger.warning("CSRF validation failed: %s", error.description)
    flash("Security validation failed. Please refresh the page and try again.", "error")
    return render_template("dashboard.html", stats_json="null")


if __name__ == "__main__":
    port = int(os.getenv("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
