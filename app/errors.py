class AppError(Exception):
    """Erro esperado. A mensagem pode ser mostrada ao usuário."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


class NotFound(AppError):
    def __init__(self, message="Não encontrado."):
        super().__init__(message, 404)


class CompileError(AppError):
    def __init__(self, errors: list[dict]):
        self.errors = errors
        lines = []
        for e in errors:
            where = f"{e['file']}, linha {e['line']}, coluna {e['column']}: " if e.get("line") else ""
            lines.append(where + e["message"])
        super().__init__("A compilação falhou. Nada foi salvo e a prévia não mudou.\n" + "\n".join(lines), 422)
