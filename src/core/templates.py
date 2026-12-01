import os
from fastapi import Request
from fastapi.templating import Jinja2Templates
from jinja2 import pass_context
from core.config import BASE_DIR


def session_context_processor(request: Request):
    return {"session": request.session}


templates = Jinja2Templates(
    directory=os.path.join(BASE_DIR, "templates"),
    context_processors=[session_context_processor]
)


@pass_context
def get_flashed_messages(context, **kwargs):
    request = context.get("request")
    if request and "_messages" in request.session:
        messages = request.session["_messages"]
        del request.session["_messages"]
        return messages
    return []


def flash(request: Request, message: str, category: str = "info"):
    if "_messages" not in request.session:
        request.session["_messages"] = []
    request.session["_messages"].append((category, message))


templates.env.globals['get_flashed_messages'] = get_flashed_messages


def register_url_for(fastapi_app):
    """Daftarkan helper url_for milik FastAPI agar kompatibel dengan template Jinja2."""
    def custom_url_for(name: str, **path_params):
        try:
            if name == 'static' and 'filename' in path_params:
                path_params['path'] = path_params.pop('filename')
            return fastapi_app.url_path_for(name, **path_params)
        except Exception:
            return "#"

    templates.env.globals['url_for'] = custom_url_for