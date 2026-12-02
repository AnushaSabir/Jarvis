from core.registry import tool

@tool("Ye tool kya karta hai, AI ko batao.")
def my_tool(text: str) -> str:
    return f"{text} done"
    
