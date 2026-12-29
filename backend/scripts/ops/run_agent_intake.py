"""One-off intake demo; requires configured model/search credentials and live integrations.

Run from backend: venv/Scripts/python.exe scripts/ops/run_agent_intake.py "需求描述".
The command calls configured external services and may incur provider usage charges.
"""
import argparse
import asyncio
import json
from pathlib import Path
import sys

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root))

from app.agents.graph.intake import run_intake
from app.agents.llm.manager import LLMManager
from app.agents.tools.mcp_gateway import MCPGateway
from app.agents.tools.tourism_research import ProjectTourismSearchTools
from app.core.config import settings
from app.db.session import SessionLocal


async def main():
    parser = argparse.ArgumentParser(description='运行旅游 Agent 需求分析流程')
    parser.add_argument('user_input', help='自然语言旅行需求')
    args = parser.parse_args()
    tools = ProjectTourismSearchTools(SessionLocal, settings, MCPGateway(settings))
    result = await run_intake(args.user_input, llm_manager=LLMManager(settings), destination_tools=tools)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    asyncio.run(main())
