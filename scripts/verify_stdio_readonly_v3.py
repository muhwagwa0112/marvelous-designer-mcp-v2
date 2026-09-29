"""Exercise the installed MCP stdio process with one native read-only tool call."""

import argparse
import asyncio
import json
from datetime import timedelta
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def run(args):
    params = StdioServerParameters(
        command=str(args.python.resolve()),
        args=['-I', '-m', 'marvd_mcp', '--deployment', str(args.deployment.resolve())],
    )
    report = {
        'scope': 'installed_stdio_initialize_discovery_and_native_scene_inspect',
        'mutations_requested': False,
        'complete_work_order_verified': False,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.output.exists():
        raise RuntimeError('Refusing to replace existing evidence')
    try:
        async with (
            stdio_client(params) as (reader, writer),
            ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=120)) as client,
        ):
            initialized = await client.initialize()
            report['initialize'] = initialized.model_dump(mode='json')
            listing = await client.list_tools()
            report['tools'] = [tool.name for tool in listing.tools]
            required = {'md_scene_inspect', 'md_plan_seal', 'md_plan_apply', 'md_plan_restore'}
            if not required.issubset(report['tools']):
                raise RuntimeError('Required first-edit tools not advertised')
            response = await client.call_tool('md_scene_inspect', {'pid': args.pid})
            report['response'] = response.model_dump(mode='json')
            if response.isError:
                raise RuntimeError('Native scene inspection tool failed')
            value = response.structuredContent
            if value is None:
                value = json.loads(response.content[0].text)
            if not isinstance(value.get('snapshot'), dict):
                raise RuntimeError('Native snapshot missing')
            report['status'] = 'passed'
            report['observed_patterns'] = value['snapshot']['patterns_count']
    except BaseException as error:
        report.update(status='failed', error_type=type(error).__name__)
        raise
    finally:
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(
        json.dumps(
            {
                'status': report['status'],
                'output': str(args.output.resolve()),
                'scope': report['scope'],
                'observed_patterns': report['observed_patterns'],
            }
        )
    )


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--python', type=Path, required=True)
    parser.add_argument('--deployment', type=Path, required=True)
    parser.add_argument('--pid', type=int, required=True)
    parser.add_argument('--output', type=Path, required=True)
    asyncio.run(run(parser.parse_args()))
