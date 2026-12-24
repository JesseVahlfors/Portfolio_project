from django.core.exceptions import RequestDataTooBig
from django.http import JsonResponse
from django.views.generic import TemplateView, View

from home.public_context import PublicContentMixin

from .services import parse
from .services.scanner import MAX_DEPTH, JSONDepthError, JSONSyntaxError

MAX_PASTED_JSON_BYTES = 512 * 1024
MAX_JSON_FILE_BYTES = 512 * 1024


class ParserDemoView(PublicContentMixin, TemplateView):
    template_name = 'json_parser/json_parser.html'


class ParseJSONAjaxView(View):
    def post(self, request):
        def bad_request(message):
            return JsonResponse({"status": "error", "message": message}, status=400)

        try:
            raw_json = request.POST.get("json_input")
            json_file = request.FILES.get("json_file")

            if json_file is not None:
                if not json_file.name.lower().endswith(".json"):
                    return bad_request("Please upload a .json file.")
                if json_file.size > MAX_JSON_FILE_BYTES:
                    return bad_request("JSON file is too large (max 512 KiB).")
                json_str = json_file.read().decode("utf-8")
            elif raw_json:
                # The character count avoids encoding inputs already over the limit.
                if (
                    len(raw_json) > MAX_PASTED_JSON_BYTES
                    or len(raw_json.encode("utf-8")) > MAX_PASTED_JSON_BYTES
                ):
                    return bad_request("Pasted JSON is too large (max 512 KiB).")
                json_str = raw_json
            else:
                return bad_request("Please paste JSON or upload a .json file.")

            parsed_data = parse(json_str)
            return JsonResponse(
                {"status": "success", "data": parsed_data},
                json_dumps_params={"allow_nan": False},
            )
        except RequestDataTooBig:
            return bad_request("Request is too large. Paste or upload up to 512 KiB.")
        except UnicodeDecodeError:
            return bad_request("JSON files must use UTF-8 encoding.")
        except JSONDepthError:
            return bad_request(f"JSON nesting is too deep (max {MAX_DEPTH} levels).")
        except JSONSyntaxError as error:
            return bad_request(f"Invalid JSON at line {error.line}, column {error.column}. {error.reason}.")
        except Exception:
            return bad_request("Unable to parse the JSON input.")
