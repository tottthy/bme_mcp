"""
Aviation weather CLI agent - simple version.

Connects to the four MCP servers (OurAirports, adsb.lol, AviationWeather.gov,
Open-Meteo), reads questions from the command line and lets a local LLM
(OpenAI-compatible API, e.g. LM Studio) decide which tools to call.

It prints the token count of every LLM call, every tool call, and a token
summary after every answer.

Prerequisite: the four servers are running.
Start:  python agent.py
"""

import asyncio
import json
import re
import sys
from contextlib import AsyncExitStack
from datetime import datetime, timezone

from fastmcp import Client
from openai import AsyncOpenAI

LLM_URL = "http://192.168.212.70:1234/v1"
#LLM_URL = "http://152.66.247.121:1234/v1"
MODEL = None          # None = use the first model loaded in LM Studio
MAX_STEPS = 10        # max LLM calls per question

SERVERS = {
    "airports": "http://127.0.0.1:8001/mcp",
    "adsb": "http://127.0.0.1:8002/mcp",
    "aviationweather": "http://127.0.0.1:8003/mcp",
    "openmeteo": "http://127.0.0.1:8004/mcp",
}

SYSTEM_PROMPT = """You are an aviation weather assistant. Use the available tools to answer.
- To find an airport's ICAO code or coordinates, use the airport tools first.
- METAR is the current observation, TAF is the airport forecast (usually up to 30 hours).
  For other places or longer ranges, use the Open-Meteo forecast tools with coordinates.
- Live aircraft positions come from the ADS-B tools.
- If a tool returns an error, try to fix the input or tell the user.
- This is for educational use only, never for real flight planning.
- Answer concisely, in the user's language.
- Use plain text only: no emoji, no icons, no special Unicode symbols.
  Write negative numbers with the normal hyphen-minus (-), e.g. -4.1 \u00b0C.
Current UTC time: {now}"""


async def main() -> None:
    # Git Bash on Windows may use an old code page (cp1250); switch the console to UTF-8
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    # Local LLM: no API key needed, but the client requires a non-empty string
    llm = AsyncOpenAI(base_url=LLM_URL, api_key="not-needed")
    model = MODEL or (await llm.models.list()).data[0].id

    async with AsyncExitStack() as stack:
        # 1. Connect to the MCP servers and collect their tools in OpenAI format
        tools = []
        tool_owner = {}   # tool name -> (server name, client)
        for server_name, url in SERVERS.items():
            try:
                client = await stack.enter_async_context(Client(url))
                server_tools = await client.list_tools()
            except Exception as exc:
                print(f"WARNING: cannot connect to {server_name} ({url}): {exc}")
                continue
            for tool in server_tools:
                tools.append({
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": tool.input_schema,
                    },
                })
                tool_owner[tool.name] = (server_name, client)
            print(f"Connected to {server_name} ({len(server_tools)} tools)")

        if not tools:
            print("No MCP server is reachable. Start the servers first.")
            return

        print(f"\nLLM: {LLM_URL} | model: {model} | tools: {len(tools)}")
        print("Type your question ('exit' to quit, 'reset' to clear the conversation).\n")

        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        messages = [{"role": "system", "content": SYSTEM_PROMPT.format(now=now)}]
        session_in = session_out = 0

        # 2. Question loop
        while True:
            question = input("You: ").strip()
            if question.lower() in ("exit", "quit"):
                break
            if question.lower() == "reset":
                messages = messages[:1]   # keep only the system prompt
                print("(Conversation cleared)\n")
                continue
            if not question:
                continue
            messages.append({"role": "user", "content": question})

            question_in = question_out = 0
            used_tools = []
            answer = "(No final answer within the step limit.)"

            # 3. LLM <-> tool loop for one question
            for step in range(1, MAX_STEPS + 1):
                response = await llm.chat.completions.create(model=model, messages=messages, tools=tools)
                if response.usage:
                    question_in += response.usage.prompt_tokens
                    question_out += response.usage.completion_tokens
                    print(f"Step {step}: LLM call | tokens in={response.usage.prompt_tokens} "
                          f"out={response.usage.completion_tokens}")

                message = response.choices[0].message

                # No tool call -> this is the final answer
                if not message.tool_calls:
                    answer = message.content or ""
                    messages.append({"role": "assistant", "content": answer})
                    break

                # Save the tool call request in the conversation
                messages.append({
                    "role": "assistant",
                    "content": message.content or "",
                    "tool_calls": [call.model_dump() for call in message.tool_calls],
                })

                # Run every requested tool on its MCP server
                for call in message.tool_calls:
                    name = call.function.name
                    server_name, client = tool_owner.get(name, ("?", None))
                    used_tools.append(name)
                    print(f"  TOOL CALL   -> [{server_name}] {name}({call.function.arguments})")
                    try:
                        args = json.loads(call.function.arguments or "{}")
                        result = await client.call_tool(name, args)
                        output = json.dumps(result.structured_content, ensure_ascii=False)
                    except Exception as exc:
                        output = json.dumps({"error": str(exc)})
                    print(f"  TOOL RESULT <- [{server_name}] {name} ({len(output)} chars)")
                    messages.append({"role": "tool", "tool_call_id": call.id, "content": output})

            # Plain text only: replace typographic minus/dashes/quotes with ASCII,
            # then keep line breaks and Latin letters (with accents), drop emoji and symbols
            answer = answer.translate(str.maketrans({
                "\u2212": "-", "\u2013": "-", "\u2014": "-",
                "\u201e": '"', "\u201c": '"', "\u201d": '"', "\u2018": "'", "\u2019": "'",
            }))
            answer = "".join(ch for ch in answer if ch == "\n" or " " <= ch < "\u0250")
            answer = re.sub(r" {2,}", " ", answer).strip()

            session_in += question_in
            session_out += question_out
            print(f"\nAgent: {answer}\n")
            print(f"  Question tokens: input={question_in} output={question_out}")
            print(f"  Tools used     : {' -> '.join(used_tools) or '-'}")
            print(f"  Session tokens : input={session_in} output={session_out}\n")


if __name__ == "__main__":
    asyncio.run(main())
