# IPTV Unifier

Consolidador Python de índices M3U de canais gratuitos e autorizados. Não hospeda áudio, vídeo ou proxy. Sem dependências externas. Python 3.10+.

## Fontes

- [IPTV-ORG](https://github.com/iptv-org/iptv): índice mundial.
- [Free-TV](https://github.com/Free-TV/IPTV): lista mundial.
- [Free-Codecs](https://www.free-codecs.com/app/iptv-finder/playlist/): categorias; deriva do IPTV-ORG. Os seis URLs fornecidos estão cadastrados; outras dez categorias conhecidas e novos links de categoria detectados no catálogo são testados como candidatos. Um HTTP bem-sucedido não é suficiente: o conteúdo deve ser um índice M3U válido.
- As listas por país do Free-Codecs já derivam do índice mundial; nesta versão não se tenta adivinhar seus caminhos de arquivo. Links diretos M3U encontrados no catálogo são considerados.

## Executar

```sh
python3 -m unittest discover -s tests -v
python3 merge.py --review .review
```

O relatório `public/report.json` mostra entradas, falhas de fonte, duplicados, canais aprovados e aprovações ausentes. `.review/candidates.json` contém URLs e hashes para revisão local; nunca faça commit ou publique esse arquivo. Não abre os vídeos. M3U bem-formado não prova reprodução nem autorização.

### Revisão de direitos

A lista de aprovações começa vazia. Para aprovar um stream, confirme que seu titular autoriza o acesso e a inclusão do link em uma lista pública, que o URL não contém credenciais privadas ou acesso temporário, e que a publicação respeita regras geográficas e de logotipo. Copie o SHA-256 da URL exata de `.review/candidates.json` para `approvals.json`:

```json
{"approved":[{"sha256":"<64 caracteres hexadecimais do candidato>","evidence":"URL ou referência da autorização e data da revisão"}]}
```

Não aprove em massa só porque uma playlist afirma listar canais grátis. O programa exige um registro de evidência, mas não verifica direitos automaticamente. Se uma URL mudar, ela precisa de nova revisão. Se alguma aprovação ficar ausente ou nenhuma for encontrada, o deploy não ocorre: revise o relatório antes de remover aprovações antigas. Revogue qualquer stream cuja autorização expire.

## Deduplicação

Agrupa URL exata ou tvg-id, ou nome normalizado + tvg-country quando não existe ID. Sem esses sinais mantém homônimos distintos. A publicação considera apenas URLs aprovadas, seleciona uma por grupo, preserva os atributos EXTINF e logos, reúne categorias e não expõe alternativas não aprovadas. Metadados de fontes distintas podem divergir; não há teste de resolução, saúde ou reprodução. Manifests HLS individuais, URLs não HTTP(S), arquivos HTML e entradas inválidas são rejeitados. Opções privadas de player, cabeçalhos e EPG global não são exportados; streams que dependem delas podem não tocar.

## Publicar de forma estável (GitHub Pages)

1. Crie um repositório novo, preferencialmente público **somente para código/configuração autorizada**, com nome `iptv-unifier`. Nenhum repo existente precisa ser alterado.
2. Em Settings > Pages, selecione GitHub Actions como fonte de publicação.
3. Em Settings > Secrets and variables > Actions > Variables, crie a variável `PUBLISH_ENABLED` com valor `true` **após revisão**.
4. Após inserir aprovações verificadas, execute Actions > IPTV - atualizar e publicar > Run workflow.
5. Veja o relatório de fontes no artifact e confirme o deployment. A rotina também roda a cada seis horas (UTC, sujeito a atrasos do GitHub).

Endereço esperado (não existe antes do primeiro deploy bem-sucedido): `https://<usuario>.github.io/iptv-unifier/tv.m3u`. Categorias: `news-tv.m3u`, `sports-tv.m3u` etc., quando existirem canais autorizados. Para encurtar, use nome curto de repo ou domínio próprio configurado no Pages. Um encurtador HTTP pode funcionar, mas depende do player aceitar redirecionamentos; prefira a URL direta. GitHub Pages gratuito pode exigir repositório público; não coloque segredos no repo.

O workflow só envia arquivos estáticos e relatório agregado. Sem aprovações ou se faltar uma URL aprovada, não publica. Não substitui automaticamente uma URL autorizada por outra não revisada. O Pages mantém o último deploy bem-sucedido; se desejar revogar imediatamente um conteúdo, despublique o Pages enquanto corrige a lista.

[Documentação oficial GitHub Pages](https://docs.github.com/en/pages/getting-started-with-github-pages/using-custom-workflows-with-github-pages).
