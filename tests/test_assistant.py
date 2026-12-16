from unittest.mock import Mock

from google.genai import types

from optibot.assistant import NO_ANSWER, PROMPT, ask, verified_reply
from optibot.store import OWNER


def context(key: int, host="support.optisigns.com", owner=OWNER):
    fields = {
        "owner": owner,
        "article_id": str(key),
        "title": f"Title {key}",
        "url": f"https://{host}/hc/en-us/articles/{key}-Example",
    }
    return {
        "retrieved_context": {
            "custom_metadata": [{"key": k, "string_value": v} for k, v in fields.items()]
        }
    }


def result(text, chunks, indices):
    return types.GenerateContentResponse.model_validate(
        {
            "candidates": [
                {
                    "content": {"parts": [{"text": text}], "role": "model"},
                    "grounding_metadata": {
                        "grounding_chunks": chunks,
                        "grounding_supports": [{"grounding_chunk_indices": indices}],
                    },
                }
            ]
        }
    )


def test_cites_at_most_three_supported_sources_deduplicated_in_order():
    sources = [
        context(1),
        context(2),
        context(3),
        context(4),
        context(5, "bad.example"),
        context(6, owner="other"),
    ]
    text = "Use [Apps](https://invented.example).\n* Article URL: https://bad.example"
    reply = verified_reply(result(text, sources, [99, 4, 5, 1, 1, 0, 2, 3]))
    assert reply.text == "Use Apps."
    assert [s.title for s in reply.sources] == ["Title 2", "Title 1", "Title 3"]
    assert reply.render().count("Article URL:") == 3


def test_never_treat_unverified_output_as_grounded():
    for response in (
        result("Fabrication", [context(1)], []),
        result("Fabrication", [context(1, "bad.example")], [0]),
        types.GenerateContentResponse(),
    ):
        assert verified_reply(response).render() == NO_ANSWER


def test_excerpt_is_selected_from_supported_document_text_only():
    first, second, unrelated = context(1), context(1), context(2)
    first["retrieved_context"]["text"] = "Welcome to the portal."
    second["retrieved_context"]["text"] = (
        "Article URL: https://example.com/a\nOpen **Files/Assets** and select **Apps**. Choose YouTube."
    )
    unrelated["retrieved_context"]["text"] = "Never include this unreferenced context."
    response = result("Select Apps.", [first, second, unrelated], [0, 1])
    response.candidates[0].grounding_metadata.grounding_supports[0].segment = types.Segment(
        text="Open Files/Assets and select Apps."
    )
    answer = verified_reply(response)
    assert len(answer.sources) == 1
    assert answer.sources[0].excerpt == "Open Files/Assets and select Apps. Choose YouTube."
    assert answer.render().count("Article URL:") == 1


def test_limit_bullets_and_pass_exact_prompt_through_sdk():
    client = Mock()
    client.models.generate_content.return_value = result(
        "\n".join(f"* item {i}" for i in range(8)), [context(2)], [0]
    )
    reply = ask(client, "store", "question", [("prior", "response")] * 6)
    assert reply.text.count("* item") == 5
    args = client.models.generate_content.call_args.kwargs
    assert len(args["contents"]) == 7
    assert args["config"].system_instruction == PROMPT
    assert args["config"].tools[0].file_search.file_search_store_names == ["store"]
    assert PROMPT.count("•") == 4
