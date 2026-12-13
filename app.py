import secrets

from flask import (
    Flask,
    Response,
    abort,
    redirect,
    render_template,
    flash,
    request,
    session,
)
import markupsafe
from werkzeug.security import check_password_hash, generate_password_hash

import config
import db
import posts
import users

app = Flask(__name__)
app.secret_key = config.secret_key
topics_migrated = False

def check_csrf():
    if "csrf_token" not in request.form:
        abort(403)
    if request.form["csrf_token"] != session["csrf_token"]:
        abort(403)

def redirect_with_errors(errors, target):
    for error in errors:
        flash(error, "error")
    return redirect(target)

def render_with_errors(errors, template, **context):
    for error in errors:
        flash(error, "error")
    return render_template(template, **context)

@app.before_request
def before_request():
    global topics_migrated
    if not topics_migrated:
        db.migrate_topics()
        topics_migrated = True
    if request.endpoint not in ["login", "authenticate_user", "new_user", "create_user"] and session.get("username") is None:
        return redirect("/login")

@app.template_filter()
def show_lines(content):
    content = str(markupsafe.escape(content))
    content = content.replace("\n", "<br />")
    return markupsafe.Markup(content)

@app.route("/")
@app.route("/<int:page>")
def list_posts(page=1):
    search_query = request.args.get("q", "").strip()
    sort_by = request.args.get("sort", "newest")
    topic_filter = request.args.get("topic", "").strip()
    topics = posts.get_topics()

    if topic_filter not in topics:
        topic_filter = ""

    page_size = 10
    posts_amount = posts.get_posts_count(search_query, topic_filter)
    pages_amount = max(1, (posts_amount + page_size - 1) // page_size)

    if page < 1:
        return redirect("/")
    if page > pages_amount:
        return redirect(f"/{pages_amount}")

    post_rows = posts.get_posts(
        search_query,
        sort_by,
        topic=topic_filter,
        page=page,
        page_size=page_size,
    )
    liked_posts = {
        post["id"]
        for post in post_rows
        if posts.get_like(post["id"], session["user_id"])
    }
    return render_template(
        "index.html",
        posts=post_rows,
        liked_posts=liked_posts,
        username=session["username"],
        search_query=search_query,
        sort_by=sort_by,
        topic_filter=topic_filter,
        topics=topics,
        page=page,
        pages_amount=pages_amount,
    )

@app.route("/new")
def new_post():
    return render_template("new.html", topics=posts.get_topics())

@app.route("/send", methods=["POST"])
def create_post():
    check_csrf()
    content = request.form["content"]
    title = request.form["title"]
    username = session.get("username")
    file = request.files.get("picture")
    selected_topics = list(
        dict.fromkeys(topic.strip() for topic in request.form.getlist("topic"))
    )
    content = content.strip()
    title = title.strip()
    available_topics = posts.get_topics()

    errors = []
    if not title:
        errors.append("Error: Title cannot be empty")
    elif len(title) > 100:
        errors.append("Error: Title cannot exceed 100 characters")
    if not content:
        errors.append("Error: Content cannot be empty")
    elif len(content) > 1000:
        errors.append("Error: Content cannot exceed 1000 characters")
    if not selected_topics or not all(
        topic in available_topics for topic in selected_topics
    ):
        errors.append("Error: Please select a valid topic")
    if file is None or not file.filename:
        errors.append("Error: No image uploaded")
        image = None
    else:
        if (
            not file.filename.lower().endswith((".jpg", ".jpeg"))
            or file.mimetype not in ["image/jpeg", "image/jpg"]
        ):
            errors.append("Error: Only JPG images are allowed")
        image = file.read()
        if len(image) > 100 * 1024:
            errors.append("Error: Image size exceeds 100KB limit")

    if errors:
        return render_with_errors(
            errors,
            "new.html",
            topics=available_topics,
            title=title,
            content=content,
            selected_topics=selected_topics,
        )

    posts.create_post(title, content, selected_topics, username, image)
    return redirect("/")

@app.route("/post/<int:post_id>")
def show_post(post_id):
    context = render_post_context(post_id)
    if context is not None:
        return render_template("post.html", **context)
    flash("Post not found", "error")
    return redirect("/")

def render_post_context(post_id, comment_content=""):
    post_rows = posts.get_post(post_id)
    if not post_rows:
        return None
    comments = posts.get_comments(post_id)
    like_count = posts.get_like_count(post_id)
    author = users.get_username_by_id(post_rows[0]["user_id"])
    return {
        "post": post_rows[0],
        "comments": comments,
        "likes": like_count,
        "liked": bool(posts.get_like(post_id, session["user_id"])),
        "author": author[0]["username"],
        "username": session.get("username"),
        "owner": session.get("user_id") == post_rows[0]["user_id"],
        "comment_content": comment_content,
    }

@app.route("/post/<int:post_id>/picture")
def show_post_picture(post_id):
    rows = posts.get_picture(post_id)
    if not rows or rows[0]["picture"] is None:
        abort(404)
    return Response(rows[0]["picture"], mimetype="image/jpeg")

@app.route("/edit_post/<int:post_id>")
def edit_post(post_id):
    post_rows = posts.get_post(post_id)
    if not post_rows:
        flash("Post not found", "error")
        return redirect("/")
    post_user_id = post_rows[0]["user_id"]
    user_id = session.get("user_id")
    if post_user_id != user_id:
        flash("You are not authorized to edit this post", "error")
        return redirect(f"/post/{post_id}")
    return render_template(
        "edit_post.html",
        post=post_rows[0],
        topics=posts.get_topics(),
        selected_topics=posts.get_post_topics(post_id),
    )

@app.route("/update_post/<int:post_id>", methods=["POST"])
def update_post(post_id):
    check_csrf()
    post_rows = posts.get_post(post_id)
    if not post_rows:
        flash("Post not found", "error")
        return redirect("/")
    post_user_id = post_rows[0]["user_id"]
    user_id = session.get("user_id")
    title = request.form["title"]
    content = request.form["content"]

    if post_user_id != user_id:
        flash("You are not authorized to edit this post", "error")
        return redirect(f"/post/{post_id}")
    selected_topics = list(
        dict.fromkeys(topic.strip() for topic in request.form.getlist("topic"))
    )
    available_topics = posts.get_topics()
    errors = []
    if not selected_topics or not all(
        topic in available_topics for topic in selected_topics
    ):
        errors.append("Error: Please select a valid topic")
    if not title:
        errors.append("Error: Title cannot be empty")
    elif len(title) > 100:
        errors.append("Error: Title cannot exceed 100 characters")
    if not content:
        errors.append("Error: Content cannot be empty")
    elif len(content) > 1000:
        errors.append("Error: Content cannot exceed 1000 characters")
    if errors:
        return render_with_errors(
            errors,
            "edit_post.html",
            post=post_rows[0],
            topics=available_topics,
            selected_topics=selected_topics,
            title=title,
            content=content,
        )

    posts.update_post(post_id, title, content, selected_topics)
    return redirect(f"/post/{post_id}")

@app.route("/delete/<int:post_id>", methods=["POST"])
def delete_post(post_id):
    check_csrf()
    post_rows = posts.get_post_user_id(post_id)
    if not post_rows:
        flash("Post not found", "error")
        return redirect("/")
    post_user_id = post_rows[0]["user_id"] if post_rows else None
    user_id = session.get("user_id")
    if post_user_id == user_id:
        posts.delete_post(post_id)
    else:
        flash("You are not authorized to delete this post", "error")
        return redirect(f"/post/{post_id}")
    return redirect("/")

@app.route("/comment/<int:post_id>", methods=["POST"])
def create_comment(post_id):
    check_csrf()
    content = request.form["content"]
    user_id = session.get("user_id")
    content = content.strip()

    errors = []
    if not content:
        errors.append("Error: Comment content cannot be empty")
    elif len(content) > 160:
        errors.append("Error: Comment content cannot exceed 160 characters")
    if errors:
        context = render_post_context(post_id, content)
        if context is not None:
            return render_with_errors(errors, "post.html", **context)
        flash("Post not found", "error")
        return redirect("/")

    posts.create_comment(post_id, content, user_id)
    return redirect(f"/post/{post_id}")

@app.route("/delete_comment/<int:comment_id>", methods=["POST"])
def delete_comment(comment_id):
    check_csrf()
    comment_rows = posts.get_comment(comment_id)
    comment_user_id = comment_rows[0]["user_id"] if comment_rows else None
    post_id = comment_rows[0]["post_id"] if comment_rows else None
    user_id = session.get("user_id")
    if comment_user_id == user_id:
        flash("Comment deleted successfully", "success")
        posts.delete_comment(comment_id)
    else:
        flash("You are not authorized to delete this comment", "error")
        return redirect(f"/post/{post_id}")
    return redirect(f"/post/{post_id}")

@app.route("/like/<int:post_id>", methods=["POST"])
def toggle_post_like(post_id):
    check_csrf()
    user_id = session.get("user_id")
    existing_like = posts.get_like(post_id, user_id)
    if not existing_like:
        posts.add_like(post_id, user_id)
    if existing_like:
        posts.remove_like(post_id, user_id)
    return_to = request.form.get("return_to")
    if not return_to or not return_to.startswith("/") or return_to.startswith("//"):
        return_to = f"/post/{post_id}"
    return redirect(return_to)

# User Management

@app.route("/new_user")
def new_user():
    return render_template("new_user.html")

@app.route("/send_user", methods=["POST"])
def create_user():
    username = request.form["username"]
    password1 = request.form["password1"]
    password2 = request.form["password2"]
    username = username.strip()

    errors = []
    if not username:
        errors.append("Username cannot be empty")
    elif len(username) < 4 or len(username) > 16:
        errors.append("Username must be between 4 and 16 characters long")
    if not password1 or not password2:
        errors.append("Password cannot be empty")
    if password1 and (len(password1) < 8 or len(password1) > 20):
        errors.append("Password must be between 8 and 20 characters long")
    if password1 != password2:
        errors.append("Passwords do not match")
    if username and users.get_user_by_username(username):
        errors.append("Username already exists")
    if errors:
        return render_with_errors(
            errors, "new_user.html", username=username
        )

    hashed_password = generate_password_hash(password1)
    if not users.create_user(username, hashed_password):
        return render_with_errors(
            ["Username already exists"], "new_user.html", username=username
        )

    flash("User created successfully. Please log in.", "success")
    return redirect("/")

@app.route("/login")
def login():
    return render_template("login.html")

@app.route("/send_login", methods=["POST"])
def authenticate_user():
    username = request.form["username"]
    password = request.form["password"]

    errors = []
    if not username:
        errors.append("Username cannot be empty")
    if not password:
        errors.append("Password cannot be empty")
    if errors:
        return render_with_errors(errors, "login.html", username=username)

    user = users.get_user_by_username(username)

    if user and check_password_hash(user[0]["password_hash"], password):
        session["username"] = username
        session["user_id"] = user[0]["id"]
        session["csrf_token"] = secrets.token_hex(16)
        return redirect("/")

    return render_with_errors(
        ["Invalid username or password"], "login.html", username=username
    )

@app.route("/logout", methods=["POST"])
def logout():
    check_csrf()
    del session["username"]
    del session["user_id"]
    return redirect("/login")

@app.route("/user/<username>")
def show_user_profile(username):
    user = users.get_user_by_username(username)
    if not user:
        flash("User not found", "error")
        return redirect("/")
    user_id = user[0]["id"]
    user_posts = posts.get_posts_by_user(user_id)
    liked_posts = {
        post["id"]
        for post in user_posts
        if posts.get_like(post["id"], session["user_id"])
    }
    total_posts = len(user_posts)
    total_likes = sum(posts.get_like_count(post["id"]) for post in user_posts)
    return render_template(
        "user.html",
        user=user[0], 
        posts=user_posts,
        liked_posts=liked_posts,
        total_posts=total_posts,
        total_likes=total_likes,
        username=session.get("username")
    )
