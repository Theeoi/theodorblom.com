"""Views for the /blog url."""

from collections.abc import Sequence
from typing import TypedDict, cast

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required
from markdown import markdown
from slugify import slugify
from sqlalchemy import select

from app.database import db
from app.database.models import Blogpost

blog = Blueprint("blog", __name__, url_prefix="/blog")


class _BlogpostFormFields(TypedDict):
    title: str
    slug: str
    tags: str
    content: str
    published: bool


def _validated_post_form(
    blogpost: Blogpost | None = None,
) -> _BlogpostFormFields | None:
    """Return normalized fields, or flash a validation error and return None."""
    title = request.form.get("title", "")
    slug = slugify(title)
    slug_exists: Blogpost | None = db.session.scalar(
        select(Blogpost).where(Blogpost.slug == slug)
    )

    if not title:
        flash("Title is too short!", category="error")
        return None
    if not slug:
        flash("Title must generate a nonempty slug!", category="error")
        return None
    if slug_exists and (blogpost is None or slug_exists.id != blogpost.id):
        flash("Blogpost title already exists!", category="error")
        current_app.logger.warning("Attempted to create duplicate blogpost!")
        return None

    return {
        "title": title,
        "slug": slug,
        "tags": request.form.get("tags", ""),
        "content": request.form.get("content", ""),
        "published": bool(request.form.get("published")),
    }


@blog.route("/")
def index():
    """Definition of the /blog site."""
    blogposts: Sequence[Blogpost] = db.session.scalars(
        select(Blogpost)
        .where(Blogpost.published.is_(True))
        .order_by(Blogpost.date_created.desc(), Blogpost.id.desc())
    ).all()

    return render_template(
        "pages/blog/index.html.jinja", user=current_user, blogposts=blogposts
    )


@blog.route("/editor", methods=["GET", "POST"])
@login_required
def create_post():
    """Definition of the /blog/editor site."""
    drafts: Sequence[Blogpost] = db.session.scalars(
        select(Blogpost)
        .where(Blogpost.published.is_(False))
        .order_by(Blogpost.date_created.desc(), Blogpost.id.desc())
    ).all()

    if request.method == "POST":
        fields = _validated_post_form()
        if fields is not None:
            new_post = Blogpost()
            new_post.title = fields["title"]
            new_post.slug = fields["slug"]
            new_post.tags = fields["tags"]
            new_post.content = fields["content"]
            new_post.published = fields["published"]
            db.session.add(new_post)
            db.session.commit()
            flash("Blogpost created!", category="success")
            current_app.logger.info(
                f"Blogpost with id {new_post.id} was created."
            )
            return redirect(url_for("blog.post", slug=new_post.slug))

    return render_template(
        "pages/blog/editor.html.jinja",
        user=current_user,
        blogposts=drafts,
        form_values={
            "title": request.form.get("title", ""),
            "tags": request.form.get("tags", ""),
            "content": request.form.get("content", ""),
            "published": bool(request.form.get("published")),
        }
        if request.method == "POST"
        else {"title": "", "tags": "", "content": "", "published": False},
    )


@blog.route("/editor/<id>", methods=["GET", "POST"])
@login_required
def edit_post(id: int):
    """
    Definition of the /blog/editor/<id> slug.

    Opens the editor with the content of blogpost with the given <id>.
    """
    blogpost: Blogpost | None = db.session.scalar(
        select(Blogpost).where(Blogpost.id == id)
    )
    drafts: Sequence[Blogpost] = db.session.scalars(
        select(Blogpost)
        .where(Blogpost.published.is_(False))
        .order_by(Blogpost.date_created.desc(), Blogpost.id.desc())
    ).all()

    if not blogpost:
        flash(
            "Blogpost does not exist and can not be edited.", category="error"
        )
        return redirect(url_for("blog.index"))
    else:
        if request.method == "POST":
            fields = _validated_post_form(blogpost)
            if fields is not None:
                blogpost.slug = fields["slug"]
                blogpost.title = fields["title"]
                blogpost.tags = fields["tags"]
                blogpost.content = fields["content"]
                blogpost.published = fields["published"]

                db.session.add(blogpost)
                db.session.commit()
                flash("Blogpost edited!", category="success")
                current_app.logger.info(
                    f"Blogpost with id {blogpost.id} was edited."
                )
                return redirect(url_for("blog.post", slug=blogpost.slug))

    return render_template(
        "pages/blog/editor.html.jinja",
        user=current_user,
        blogposts=drafts,
        form_values={
            "title": request.form.get("title", ""),
            "tags": request.form.get("tags", ""),
            "content": request.form.get("content", ""),
            "published": bool(request.form.get("published")),
        }
        if request.method == "POST"
        else {
            "title": blogpost.title,
            "tags": blogpost.tags or "",
            "content": blogpost.content,
            "published": blogpost.published,
        },
    )


@blog.route("/delete/<id>")
@login_required
def delete_post(id: int):
    """
    Definition of the /blog/delete/<id> slug.

    Deletes blogpost with the given <id>.
    """
    blogpost: Blogpost | None = db.session.scalar(
        select(Blogpost).where(Blogpost.id == id)
    )

    if not blogpost:
        flash(
            "Blogpost does not exist and could not be deleted.",
            category="error",
        )
        current_app.logger.warning(
            "Deletion of non-existing blogpost was attempted."
        )
    else:
        db.session.delete(blogpost)
        db.session.commit()
        flash("Post successfully deleted.", category="success")
        current_app.logger.info(f"Blogpost with id {blogpost.id} was deleted.")

    return redirect(url_for("blog.index"))


@blog.route("/post/<slug>")
def post(slug: str):
    """
    Definition of the /blog/post/<slug> site.

    This is where the blogpost with the specified slug is viewed.
    """
    blogpost: Blogpost | None = db.session.scalar(
        select(Blogpost).where(Blogpost.slug == slug)
    )

    if not blogpost or (
        not blogpost.published and not cast(bool, current_user.is_authenticated)
    ):
        abort(404)

    html = markdown(
        blogpost.content or "",
        extensions=["toc", "fenced_code", "codehilite", "sane_lists"],
    )

    return render_template(
        "pages/blog/post.html.jinja",
        user=current_user,
        blogpost=blogpost,
        html=html,
    )
