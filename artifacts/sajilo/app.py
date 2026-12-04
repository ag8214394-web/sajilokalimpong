import os
from datetime import timedelta
from flask import Flask, Response, g, jsonify, redirect, render_template, request
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import generate_password_hash
from server.database import initialize, close_db
from server.security import APIError, load_user
from server.auth import auth
from server.marketplace import marketplace
from server.owner import owner
from server.payments import payments
from server.whatsapp_webhook import whatsapp_webhook
from server.customer import customer
from server.scheduling import scheduling
from server.arrival import arrival, purge_locations, start_retention_worker
from server.referrals import referrals
from server.provider_applications import provider_applications
from server.emergency import EMERGENCY_CONTACTS, VERIFIED_ON


def create_app():
    app = Flask(__name__)
    secret = os.environ.get("SESSION_SECRET")
    if not secret:
        raise RuntimeError("SESSION_SECRET must be configured before starting Sajilo.")
    app.config.update(
        SECRET_KEY=secret,
        SESSION_COOKIE_NAME="sajilo_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("SAJILO_ENV") == "production",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        SESSION_REFRESH_EACH_REQUEST=True,
        MAX_CONTENT_LENGTH=32 * 1024,
        DUMMY_PASSWORD_HASH=generate_password_hash(os.urandom(32).hex()),
    )
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    initialize()
    app.teardown_appcontext(close_db)
    app.before_request(load_user)
    app.register_blueprint(auth)
    app.register_blueprint(marketplace)
    app.register_blueprint(owner)
    app.register_blueprint(payments)
    app.register_blueprint(whatsapp_webhook)
    app.register_blueprint(customer)
    app.register_blueprint(scheduling)
    app.register_blueprint(arrival)
    app.register_blueprint(referrals)
    app.register_blueprint(provider_applications)
    start_retention_worker()

    @app.cli.command("cleanup-customer-photos")
    def cleanup_customer_photos():
        """Retry expired-upload and replaced-image cleanup from durable queues."""
        from server.customer_storage import cleanup
        from server.database import get_db
        cleanup(get_db(), limit=100)

    @app.cli.command("cleanup-provider-documents")
    def cleanup_provider_documents():
        """Remove expired drafts and reviewed provider IDs; retry private-object deletion."""
        from server.provider_storage import cleanup
        from server.database import get_db
        cleanup(get_db(), limit=100)

    @app.cli.command("cleanup-provider-locations")
    def cleanup_provider_locations():
        """Purge old latest-point coordinates even when nobody reads their booking."""
        from server.database import get_db
        with get_db() as db:
            purge_locations(db)

    @app.errorhandler(APIError)
    def api_error(error):
        return jsonify(error=error.message), error.status

    @app.errorhandler(413)
    def too_large(_error):
        return jsonify(error="Request is too large."), 413

    @app.errorhandler(404)
    def missing(_error):
        if request.path.startswith("/sajilo-api"):
            return jsonify(error="API endpoint not found."), 404
        return render_template("index.html"), 404

    @app.errorhandler(500)
    def unexpected(_error):
        if request.path.startswith("/sajilo-api"):
            return jsonify(error="An unexpected error occurred. Please try again."), 500
        return "Sajilo encountered a server error. Please try again.", 500

    @app.after_request
    def headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(self)"
        if not request.path.startswith("/static/") and "Cache-Control" not in response.headers:
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/robots.txt")
    def robots():
        body = ("User-agent: *\nAllow: /\nDisallow: /services\nDisallow: /book\nDisallow: /dashboard\n"
                "Disallow: /provider/dashboard\nDisallow: /owner-admin\nDisallow: /sajilo-api/\n\n"
                f"Sitemap: {request.url_root}sitemap.xml\n")
        return Response(body, mimetype="text/plain")

    @app.get("/sitemap.xml")
    def sitemap():
        urls = "".join(f"<url><loc>{request.url_root.rstrip('/')}{path}</loc></url>"
                       for path in ("/privacy-policy", "/emergency"))
        xml = f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>'
        return Response(xml, mimetype="application/xml")

    @app.get("/privacy-policy")
    @app.get("/privacy")
    def privacy_policy():
        return render_template("privacy_policy.html")

    @app.get("/emergency")
    def emergency_page():
        # Public read-only numbers, not a marketplace booking or dispatch request.
        return render_template("emergency.html", emergency_contacts=EMERGENCY_CONTACTS,
                               verified_on=VERIFIED_ON)

    @app.get("/")
    @app.get("/home")
    @app.get("/services")
    @app.get("/contact")
    @app.get("/cancellation-refunds")
    @app.get("/book")
    @app.get("/login")
    @app.get("/signup")
    @app.get("/dashboard")
    @app.get("/profile")
    @app.get("/favorites")
    @app.get("/schedule")
    @app.get("/alerts")
    @app.get("/rewards")
    @app.get("/rewards-settings")
    @app.get("/provider/login")
    @app.get("/provider/register")
    @app.get("/provider/dashboard")
    @app.get("/owner-admin")
    @app.get("/forgot-password")
    @app.get("/provider/forgot-password")
    @app.get("/owner-admin/recover")
    def frontend():
        public_auth_pages = {
            "/login", "/signup", "/provider/login", "/provider/register",
            "/forgot-password", "/provider/forgot-password",
            "/owner-admin", "/owner-admin/recover",
            "/contact", "/cancellation-refunds",
        }
        if g.user and request.path == "/":
            destination = "/owner-admin" if g.user["role"] == "admin" else (
                "/provider/dashboard" if g.user["role"] == "provider" else "/dashboard"
            )
            return redirect(destination, code=302)
        if not g.user and request.path not in public_auth_pages:
            return redirect("/login", code=302)
        return render_template("index.html")

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ["PORT"]), debug=False)