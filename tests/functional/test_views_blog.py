import re
from collections.abc import Generator
from datetime import timedelta

import pytest
from flask.testing import FlaskClient
from markupsafe import escape
from slugify import slugify
from sqlalchemy import delete, select

from app.database import db
from app.database.models import Blogpost


class TestIndex:
    def test_blog(self, test_client: FlaskClient) -> None:
        response = test_client.get("/blog", follow_redirects=True)
        assert response.status_code == 200
        assert b"Blogposts" in response.get_data()
        assert b'<section id="blogposts"' in response.get_data()

    def test_blog_entry(
        self, test_client: FlaskClient, blogpost: Blogpost
    ) -> None:
        assert blogpost.date_created is not None
        older_post = Blogpost()
        older_post.title = "Older post"
        older_post.slug = "older-post"
        older_post.tags = "test"
        older_post.content = "test"
        older_post.published = True
        older_post.date_created = blogpost.date_created - timedelta(days=1)

        db.session.add(older_post)
        db.session.commit()

        try:
            response = test_client.get("/blog", follow_redirects=True)
            assert response.status_code == 200
            assert f"<h3>{blogpost.title}</h3>" in response.text
            assert (
                f'class="metainfo">{blogpost.date_created.date()}'
                in response.text
            )
            assert b'<div class="tags"' in response.get_data()

            newer_slug = blogpost.slug
            older_slug = older_post.slug
            assert newer_slug is not None
            assert older_slug is not None
            assert response.text.index(newer_slug) < response.text.index(
                older_slug
            )
        finally:
            _ = db.session.execute(
                delete(Blogpost).where(Blogpost.id == older_post.id)
            )
            db.session.commit()


class TestPost:
    def test_post(self, test_client: FlaskClient, blogpost: Blogpost) -> None:
        response = test_client.get(f"/blog/post/{blogpost.slug}")
        assert response.status_code == 200
        assert b'<article class="blogpost"' in response.get_data()
        assert f"<h1>{blogpost.title}</h1>" in response.text
        assert b'<p class="tags"' in response.get_data()
        assert blogpost.date_created is not None
        assert (
            f'class="metainfo">Posted: {blogpost.date_created.date()}'
        ) in response.text
        assert b'<div id="content"' in response.get_data()

    @pytest.mark.usefixtures("authenticated_user")
    def test_post_admin(
        self, test_client: FlaskClient, blogpost: Blogpost
    ) -> None:
        response = test_client.get(f"/blog/post/{blogpost.slug}")
        assert response.status_code == 200
        assert f'href="/blog/editor/{blogpost.id}"' in response.text
        assert f'href="/blog/delete/{blogpost.id}"' in response.text

    def test_post_not_exist(self, test_client: FlaskClient) -> None:
        response = test_client.get("/blog/post/testing-slug")
        assert response.status_code == 302
        assert "/blog/" in response.headers["Location"]
        response = test_client.get(response.headers["Location"])
        assert response.status_code == 200
        assert b"No blogpost with that slug exists." in response.get_data()

    def test_delete_redirect(
        self, test_client: FlaskClient, blogpost: Blogpost
    ) -> None:
        num_posts: int = len(db.session.scalars(select(Blogpost)).all())
        response = test_client.get(f"/blog/delete/{blogpost.id}")
        assert response.status_code == 302
        assert "/auth/login" in response.headers["Location"]
        assert num_posts == len(db.session.scalars(select(Blogpost)).all())

    @pytest.mark.filterwarnings("ignore::sqlalchemy.exc.SAWarning")
    @pytest.mark.usefixtures("authenticated_user")
    def test_delete_post(
        self, test_client: FlaskClient, blogpost: Blogpost
    ) -> None:
        response = test_client.get(f"/blog/delete/{blogpost.id}")
        assert response.status_code == 302
        assert "/blog/" in response.headers["Location"]
        response = test_client.get(response.headers["Location"])
        assert response.status_code == 200
        assert b"Post successfully deleted." in response.get_data()
        assert (
            db.session.scalar(
                select(Blogpost).where(Blogpost.id == blogpost.id)
            )
            is None
        )

    @pytest.mark.usefixtures("authenticated_user")
    def test_delete_post_no_exist(self, test_client: FlaskClient) -> None:
        response = test_client.get("/blog/delete/1")
        assert response.status_code == 302
        assert "/blog/" in response.headers["Location"]
        response = test_client.get(response.headers["Location"])
        assert response.status_code == 200
        assert b"Blogpost does not exist" in response.get_data()


class TestEditor:
    def test_editor_redirect(self, test_client: FlaskClient) -> None:
        response = test_client.get("/blog/editor")
        assert response.status_code == 302
        assert "/auth/login" in response.headers["Location"]

    def test_editor_id_redirect(
        self, test_client: FlaskClient, blogpost: Blogpost
    ) -> None:
        response = test_client.get(f"/blog/editor/{blogpost.id}")
        assert response.status_code == 302
        assert "/auth/login" in response.headers["Location"]

    @pytest.mark.usefixtures("authenticated_user")
    def test_editor_page(self, test_client: FlaskClient):
        response = test_client.get("/blog/editor")
        print(response.text)
        assert response.status_code == 200
        assert b"Create blogpost" in response.get_data()
        assert b'id="title"' in response.get_data()
        assert b'id="tags"' in response.get_data()
        assert b"<textarea" in response.get_data()
        assert b'<label for="published"' in response.get_data()
        assert b'<input type="submit" id="create-post"' in response.get_data()
        assert b"Drafts" in response.get_data()

    @pytest.mark.usefixtures("authenticated_user")
    def test_create_post(
        self,
        test_client: FlaskClient,
        test_blogpost: dict[str, object],
    ):
        slug = slugify(str(test_blogpost["title"]))
        response = test_client.post("/blog/editor", data=test_blogpost)
        assert response.status_code == 302
        assert f"/blog/post/{slug}" in response.headers["Location"]
        response = test_client.get(response.headers["Location"])
        assert response.status_code == 200
        assert b"Blogpost created!" in response.get_data()
        assert (
            db.session.scalar(select(Blogpost).where(Blogpost.slug == slug))
            is not None
        )

    @pytest.mark.usefixtures("authenticated_user")
    def test_create_duplicate_post(
        self,
        test_client: FlaskClient,
        test_blogpost: dict[str, object],
    ):
        response = test_client.post("/blog/editor", data=test_blogpost)
        assert response.status_code == 200
        assert b"Blogpost title already exists!" in response.get_data()
        assert b"Create blogpost" in response.get_data()
        _ = test_client.get("/blog/delete/1")

    @pytest.mark.usefixtures("authenticated_user")
    def test_create_post_short_title(
        self,
        test_client: FlaskClient,
        test_blogpost: dict[str, object],
    ) -> None:
        DATA: dict[str, str | object] = {
            "title": "",
            "tags": test_blogpost["tags"],
            "content": test_blogpost["content"],
            "published": test_blogpost["published"],
        }
        response = test_client.post("/blog/editor", data=DATA)
        assert response.status_code == 200
        assert b"Title is too short!" in response.get_data()
        assert b"Create blogpost" in response.get_data()

    @pytest.mark.usefixtures("authenticated_user")
    def test_edit_post_no_exist(self, test_client: FlaskClient) -> None:
        missing_id = 0
        assert db.session.get(Blogpost, missing_id) is None
        response = test_client.get(f"/blog/editor/{missing_id}")
        assert response.status_code == 302
        assert "/blog" in response.headers["Location"]
        response = test_client.get(response.headers["Location"])
        assert response.status_code == 200
        assert b"Blogpost does not exist" in response.get_data()

    @pytest.mark.usefixtures("authenticated_user")
    def test_edit_post_get(
        self, test_client: FlaskClient, blogpost: Blogpost
    ) -> None:
        response = test_client.get(f"/blog/editor/{blogpost.id}")
        assert response.status_code == 200
        assert f'value="{blogpost.title}"' in response.text
        assert f'value="{blogpost.tags}"' in response.text
        assert f"{blogpost.content}</textarea" in response.text

    @pytest.mark.usefixtures("authenticated_user")
    def test_edit_post_post(
        self, test_client: FlaskClient, blogpost: Blogpost
    ) -> None:
        DATA = {
            "title": blogpost.title,
            "tags": blogpost.tags,
            "content": f"{blogpost.content} Now with an edit!",
            "published": blogpost.published,
        }
        slug = slugify(str(DATA["title"]))
        response = test_client.post(f"/blog/editor/{blogpost.id}", data=DATA)
        assert response.status_code == 302
        assert f"/blog/post/{slug}" in response.headers["Location"]
        response = test_client.get(response.headers["Location"])
        assert response.status_code == 200
        assert b"Blogpost edited!" in response.get_data()
        assert b"Now with an edit!" in response.get_data()

    @pytest.mark.usefixtures("authenticated_user")
    def test_post_markdown_overwrite(
        self, test_client: FlaskClient, blogpost: Blogpost
    ) -> None:
        blogpost.content = "**Markdown check**"
        db.session.commit()

        response = test_client.get(f"/blog/post/{blogpost.slug}")
        assert response.status_code == 200
        assert "<strong>Markdown check</strong>" in response.text

        response = test_client.get(f"/blog/editor/{blogpost.id}")
        assert response.status_code == 200
        assert "<p>" not in blogpost.content
        assert "**Markdown check**" in response.text
        db.session.refresh(blogpost)
        assert blogpost.content == "**Markdown check**"


class TestBlogpostValidation:
    """Exercise form policy through real requests, persistence, and rendering."""

    @pytest.fixture
    def posts(
        self, test_blogpost: dict[str, object]
    ) -> Generator[list[Blogpost]]:
        """Own only these posts; the module-scoped database serves other tests."""
        posts = [
            Blogpost(
                **dict(
                    test_blogpost,
                    title=title,
                    slug=slugify(title),
                    published=published,
                )
            )
            for title, published in [
                ("Validation original", True),
                ("Validation existing", False),
            ]
        ]
        db.session.add_all(posts)
        db.session.commit()
        ids = [post.id for post in posts]
        try:
            yield posts
        finally:
            db.session.rollback()
            _ = Blogpost.query.filter(
                (Blogpost.id.in_(ids)) | (Blogpost.slug == "validation-new")
            ).delete(synchronize_session="fetch")
            db.session.commit()

    @pytest.mark.parametrize(
        "editing, title, error",
        [
            pytest.param(
                False, None, "Title is too short!", id="create-missing-title"
            ),
            pytest.param(
                False,
                "!!!",
                "Title must generate a nonempty slug!",
                id="create-empty-slug",
            ),
            pytest.param(
                True,
                "!!!",
                "Title must generate a nonempty slug!",
                id="edit-empty-slug",
            ),
            pytest.param(
                True,
                "Validation existing!!!",
                "Blogpost title already exists!",
                id="edit-duplicate-slug",
            ),
        ],
    )
    @pytest.mark.usefixtures("authenticated_user")
    def test_invalid_input_does_not_change_posts(
        self,
        test_client: FlaskClient,
        posts: list[Blogpost],
        editing: bool,
        title: str | None,
        error: str,
    ) -> None:
        """Rejected titles must neither insert posts nor mutate any saved fields."""
        url = f"/blog/editor/{posts[0].id}" if editing else "/blog/editor"

        data = {"tags": "changed,tags", "content": "Changed"}
        if title is not None:
            data["title"] = title

        def snapshot():
            # Scalar rows avoid shared ORM objects masking teardown-time commits.
            db.session.expire_all()
            return db.session.execute(
                select(
                    Blogpost.id,
                    Blogpost.slug,
                    Blogpost.title,
                    Blogpost.tags,
                    Blogpost.content,
                    Blogpost.published,
                    Blogpost.date_created,
                ).order_by(Blogpost.id)
            ).all()

        before = snapshot()
        response = test_client.post(url, data=data)

        assert response.status_code == 200
        assert error in response.text
        assert snapshot() == before

    @pytest.mark.parametrize(
        "operation, content, published",
        [
            pytest.param("create", "", False, id="create-blank-draft"),
            pytest.param(
                "edit-own-title",
                None,
                True,
                id="edit-own-title-omitted-content",
            ),
            pytest.param(
                "edit-renamed", "Updated content", True, id="edit-renamed-post"
            ),
        ],
    )
    @pytest.mark.usefixtures("authenticated_user")
    def test_optional_fields_are_saved_and_render(
        self,
        test_client: FlaskClient,
        posts: list[Blogpost],
        operation: str,
        content: str | None,
        published: bool,
    ) -> None:
        """Blank/omitted content and omitted tags are valid, including own-title edits."""
        original = posts[0]
        original_id = original.id
        original_slug = original.slug
        title = (
            original.title
            if operation == "edit-own-title"
            else "Validation new"
        )
        if operation == "edit-renamed":
            title = "Validation renamed"
        slug = slugify(title)
        editing = operation != "create"
        url = f"/blog/editor/{original_id}" if editing else "/blog/editor"
        data = {"title": title}
        if content is not None:
            data["content"] = content
        if published:
            data["published"] = "True"
        count = Blogpost.query.count()

        response = test_client.post(url, data=data)

        assert response.status_code == 302
        assert response.headers["Location"] == f"/blog/post/{slug}"
        db.session.expire_all()
        saved = db.session.scalar(select(Blogpost).where(Blogpost.slug == slug))
        assert saved is not None
        saved_id = saved.id
        assert (saved.title, saved.tags, saved.content, saved.published) == (
            title,
            "",
            content or "",
            published,
        )
        assert Blogpost.query.count() == count + (0 if editing else 1)
        if editing:
            assert saved_id == original_id
        if operation == "edit-renamed":
            assert (
                db.session.scalar(
                    select(Blogpost).where(Blogpost.slug == original_slug)
                )
                is None
            )

        detail = test_client.get(response.headers["Location"])
        assert detail.status_code == 200
        assert f"<h1>{title}</h1>" in detail.text
        if content:
            assert content in detail.text
        cards = test_client.get("/blog/" if published else "/blog/editor")
        assert cards.status_code == 200
        assert f"<h3>{title}</h3>" in cards.text
        editor = test_client.get(f"/blog/editor/{saved_id}")
        assert editor.status_code == 200
        assert re.search(r'name="tags"\s+value=""', editor.text)

    def test_existing_null_tags_render_publicly_without_writes(
        self, test_client: FlaskClient, posts: list[Blogpost]
    ) -> None:
        """Legacy NULL tags must render publicly without silently repairing data."""
        original = posts[0]
        original.tags = None
        db.session.commit()
        post_id, slug, title = original.id, original.slug, original.title

        for url, heading in [("/blog/", "h3"), (f"/blog/post/{slug}", "h1")]:
            response = test_client.get(url)
            assert response.status_code == 200
            assert f"<{heading}>{title}</{heading}>" in response.text
            db.session.expire_all()
            saved = db.session.get(Blogpost, post_id)
            assert saved is not None
            assert saved.tags is None

    @pytest.mark.usefixtures("authenticated_user")
    def test_existing_null_tags_render_draft_editors_without_writes(
        self, test_client: FlaskClient, posts: list[Blogpost]
    ) -> None:
        """Draft cards and editor fields tolerate NULL tags without database writes."""
        draft = posts[1]
        draft.tags = None
        db.session.commit()
        post_id, title = draft.id, draft.title

        for url in ["/blog/editor", f"/blog/editor/{post_id}"]:
            response = test_client.get(url)
            assert response.status_code == 200
            assert f"<h3>{title}</h3>" in response.text
            assert re.search(r'name="tags"\s+value=""', response.text)
            db.session.expire_all()
            saved = db.session.get(Blogpost, post_id)
            assert saved is not None
            assert saved.tags is None


class TestEditorInput:
    @pytest.fixture
    def editable_post(self, test_client):
        post = Blogpost(
            slug="editor-input",
            title="Editor input",
            tags="stored",
            content="Stored content",
            published=False,
        )
        db.session.add(post)
        db.session.commit()
        yield post
        db.session.delete(post)
        db.session.commit()

    def test_create_defaults(self, test_client, authenticated_user):
        response = test_client.get("/blog/editor")

        assert response.status_code == 200
        assert re.search(r'name="title"\s+value=""', response.text)
        assert re.search(r'name="tags"\s+value=""', response.text)
        assert "onfocus=\"this.placeholder=''\">\n</textarea>" in response.text
        assert re.search(r'name="published"\s+value="True"', response.text)
        assert 'checked="checked"' not in response.text

    @pytest.mark.parametrize(
        "tags,published", [('"tags" & <tags>', False), ("", True), (None, True)]
    )
    def test_edit_stored_values(
        self, test_client, authenticated_user, blogpost, tags, published
    ):
        title = 'Stored "quotes" & <title>'
        content = (
            '\n# Markdown\n"quotes" &amp; </textarea><script>stored</script>\n'
        )
        # Keep NULL tags out of draft cards; their rendering belongs to #78.
        blogpost.title, blogpost.content = title, content
        blogpost.tags, blogpost.published = tags, published
        db.session.commit()

        response = test_client.get(f"/blog/editor/{blogpost.id}")

        assert response.status_code == 200
        assert re.search(
            f'name="title"\s+value="{escape(title)}"', response.text
        )
        assert re.search(
            f'name="tags"\s+value="{escape(tags or "")}"', response.text
        )
        assert (
            f"onfocus=\"this.placeholder=''\">\n{escape(content)}</textarea>"
            in response.text
        )
        assert re.search('name="published"\s+value="True"', response.text)
        assert ('checked="checked"' in response.text) == published
        assert (
            db.session.query(Blogpost.tags).filter_by(id=blogpost.id).scalar()
            == tags
        )

    @pytest.mark.parametrize("editing", [False, True], ids=["create", "edit"])
    @pytest.mark.parametrize(
        "duplicate,published,tags",
        [
            (True, True, '"tags" & <tags>'),
            (True, False, None),
            (False, True, ""),
            (False, False, ""),
        ],
        ids=[
            "duplicate-checked",
            "duplicate-unchecked-omitted-tags",
            "empty-title-checked",
            "empty-title-unchecked-empty-content",
        ],
    )
    def test_rejected_then_corrected(
        self,
        test_client,
        authenticated_user,
        blogpost,
        editable_post,
        editing,
        duplicate,
        published,
        tags,
    ):
        editable_post.published = not published
        db.session.commit()
        # Scalar snapshots catch accidental writes by the statistics teardown commit.
        posts = db.session.query(
            Blogpost.id,
            Blogpost.slug,
            Blogpost.title,
            Blogpost.tags,
            Blogpost.content,
            Blogpost.published,
            Blogpost.date_created,
        ).order_by(Blogpost.id)
        before = posts.all()
        url = f"/blog/editor/{editable_post.id}" if editing else "/blog/editor"
        title = blogpost.title + ' "!"' if duplicate else ""
        content = (
            '\n# Attempted Markdown\n"quotes" &amp; '
            "</textarea><script>attempted</script>\n"
        )
        if not duplicate and not published:
            content = ""  # Rejected for its title, not a blank-content policy.
        data = dict(title=title, content=content)
        if tags is not None:
            data["tags"] = tags
        if published:
            data["published"] = "True"

        response = test_client.post(url, data=data)

        assert response.status_code == 200
        message = (
            "Blogpost title already exists!"
            if duplicate
            else "Title is too short!"
        )
        assert message in response.text
        assert re.search(
            f'name="title"\s+value="{escape(title)}"', response.text
        )
        assert re.search(
            f'name="tags"\s+value="{escape(tags or "")}"', response.text
        )
        assert (
            f"onfocus=\"this.placeholder=''\">\n{escape(content)}</textarea>"
            in response.text
        )
        assert re.search('name="published"\s+value="True"', response.text)
        assert ('checked="checked"' in response.text) == published
        assert posts.all() == before

        response = test_client.get(url)
        assert response.status_code == 200
        stored_title = "Editor input" if editing else ""
        assert re.search(
            f'name="title"\s+ value="{stored_title}"', response.text
        )
        assert ('checked="checked"' in response.text) == (
            editing and not published
        )
        assert posts.all() == before

        data.update(title='Editor input corrected "quotes"', tags=tags or "")
        data["content"] = content or "Corrected content"
        response = test_client.post(url, data=data)
        saved = Blogpost.query.filter_by(
            slug=slugify(data["title"])
        ).one_or_none()
        try:
            assert response.status_code == 302
            assert response.headers["Location"] == "/blog/post/" + slugify(
                data["title"]
            )
            assert saved is not None
            assert (
                saved.title,
                saved.tags,
                saved.content,
                saved.published,
            ) == (
                data["title"],
                data["tags"],
                data["content"],
                published,
            )
            assert Blogpost.query.count() == len(before) + (0 if editing else 1)
            if editing:
                assert saved.id == editable_post.id
            assert [row for row in posts.all() if row.id != saved.id] == [
                row for row in before if row.id != saved.id
            ]
        finally:
            if not editing and saved is not None:
                db.session.delete(saved)
                db.session.commit()
