"""Apoio aos testes: troca as duas chamadas ao Ollama (extração e fala) por versões falsas."""

from unittest import mock

EXTRACAO_VAZIA = {
    'itens': [], 'nome_cliente': '', 'telefone': '', 'tipo': '',
    'endereco': '', 'pagamento': '', 'observacao': '',
}


class SimulaOllama:
    def simular_ollama(self, fala='ok', extracao=None, erro_extracao=None, erro_fala=None):
        """Devolve (extrair, falar): os mocks, para conferir com que argumentos foram chamados."""
        extrair = mock.patch(
            'chatbot.views.extrair_pedido',
            return_value={**EXTRACAO_VAZIA, **(extracao or {})}, side_effect=erro_extracao,
        ).start()
        falar = mock.patch('chatbot.views.gerar_fala', return_value=fala, side_effect=erro_fala).start()
        self.addCleanup(mock.patch.stopall)
        return extrair, falar
