# Kognos Download

Automação em Python para baixar **provas, gabaritos e editais** de concursos públicos anteriores, organizando tudo por banca e registrando cada arquivo em um manifesto.

A fonte principal é o [estudegratis.com.br](https://www.estudegratis.com.br), com cerca de 41 mil provas, e o objetivo é cobrir o maior número possível de bancas (Cesgranrio, Cespe, FCC, entre outras).

## O que o projeto faz

- Percorre as listagens de provas e baixa o PDF da prova, o gabarito e o edital, quando disponíveis.
- Organiza os arquivos em subpastas por banca dentro de `provas/`.
- Registra cada download em `provas/manifest.csv` (arquivo, banca, ano, cargo, tipo, origem).
- Grava o andamento e os erros em `coleta.log`.
- Pula arquivos já baixados, então pode ser interrompido e retomado sem repetir trabalho.

## Estrutura

```
Kognos_download/
├── baixar_provas.py     # script principal de coleta
├── coleta.log           # log da execução (não versionado)
├── provas/
│   ├── manifest.csv     # índice de tudo que foi baixado (versionado)
│   ├── cesgranrio/      # PDFs por banca (não versionados)
│   ├── cespe/
│   ├── fcc/
│   └── ...
└── .gitignore
```

Exemplo de nome de arquivo: `prova-administrador-petrobras-2018-prova.pdf` e `prova-administrador-petrobras-2018-gabarito.pdf`.

## Requisitos

- Python 3.10 ou superior
- Bibliotecas usadas pelo script (por exemplo `requests` e `beautifulsoup4`):

```bash
pip install requests beautifulsoup4
```

## Como usar

```bash
python baixar_provas.py
```

Os PDFs são salvos em `provas/<banca>/` e o `manifest.csv` é atualizado a cada arquivo baixado. Para acompanhar o progresso em tempo real:

```powershell
Get-Content coleta.log -Wait
```

## Versionamento (Git)

Os PDFs não vão para o repositório. Só o código e o manifesto são versionados. O `.gitignore` já cobre isso:

```gitignore
provas/**/*.pdf
coleta.log
```

Se algum PDF já estiver rastreado, pare de versionar sem apagar do disco:

```bash
git rm -r --cached --ignore-unmatch "provas/**/*.pdf"
git commit -m "Remove PDFs de provas do versionamento"
```

## Boas práticas

- Use intervalos entre requisições para não sobrecarregar os sites de origem.
- Respeite os termos de uso e o `robots.txt` de cada fonte.
- Use o material para estudo pessoal. As provas pertencem às bancas e aos órgãos organizadores.

## Observações

- O `manifest.csv` muda enquanto o script roda. Espere a coleta terminar antes de commitar.
- Fontes adicionais, como PCI Concursos e sites das próprias bancas, podem ser incluídas como novos coletores.

## Autor

José Victor (VXT) · [GitHub](https://github.com/engvxtvictor-lgtm)
