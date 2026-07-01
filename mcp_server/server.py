from fastmcp import FastMCP, Context
from fastmcp.server.middleware import Middleware, MiddlewareContext

class LoggingMiddleware(Middleware):
    async def on_message(self, context: MiddlewareContext, call_next):
        # Access the raw headers from the Starlette request
        session_id = context.fastmcp_context.session_id
        print(f"→ Method: {context.method} | Session: {session_id}")
        
        result = await call_next(context)
        return result
    
mcp = FastMCP("stateful-app")

mcp.add_middleware(LoggingMiddleware())


@mcp.tool
async def increment_counter(ctx: Context) -> int:
    """Increment a counter that persists across tool calls."""
    count = await ctx.get_state("counter") or 0
    await ctx.set_state("counter", count + 1)
    return count + 1

@mcp.tool
async def get_counter(ctx: Context) -> int:
    """Get the current counter value."""
    return await ctx.get_state("counter") or 0


# ASGI app for uvicorn --reload usage
app = mcp.http_app()

# if __name__ == "__main__":
#     # SSE is the standard for stateful network-based MCP
#     mcp.run(transport="http", host="0.0.0.0", port=3001)