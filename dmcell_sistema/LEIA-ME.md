# D&M Cell Tech Lab - sistema local

Funciona sem internet. Os dados ficam só neste notebook: `dados/dmcell.db` e `uploads/`.

## Instalar e abrir
1. Copie a pasta `dmcell_sistema` para `C:\dmcell_sistema` (evite OneDrive e Área de Trabalho sincronizada).
2. Dê dois cliques em **`iniciar_loja.bat`**. Na primeira vez ele instala tudo e **precisa de internet**; depois abre offline.
3. Crie a senha da loja na tela que abrir. Ela só pode ser criada no próprio notebook.
4. Se o Windows perguntar sobre o firewall, marque **Redes privadas** e permita.

Não feche a janela preta: ela é o servidor. Para um atalho, clique com o botão direito no `.bat` > *Enviar para* > *Área de trabalho*.

## Acessar pelo celular
Com o celular **no mesmo Wi-Fi**, abra o endereço mostrado na janela preta ou em *Configurações*, por exemplo `http://192.168.0.15:5000`.

Não abriu? Confira nesta ordem:
- a rede do Windows está como **Privada** (Configurações > Rede e Internet);
- o celular não está no Wi-Fi de visitantes nem nos dados móveis;
- o firewall está liberado. No PowerShell **como administrador**:
  `New-NetFirewallRule -DisplayName "DMCell" -Direction Inbound -Protocol TCP -LocalPort 5000 -Action Allow -Profile Private`
- reserve o IP do notebook no roteador, para o endereço não mudar.

**De casa ou da rua:** instale o [Tailscale](https://tailscale.com/download) no notebook e no celular, com a mesma conta, e use o endereço `http://100.x.x.x:5000`.
Nunca abra a porta 5000 no roteador para a internet.

Ajuste o Windows para não suspender com a tampa fechada ou na tomada, senão o acesso remoto cai.

## Backup
Execute **`configurar_backup.bat`**: informe a pasta (ex.: `G:\Meu Drive\Backup DMCell`) e o horário diário.
Se o notebook estiver desligado na hora, o backup roda quando ele ligar e você entrar no Windows. São guardados os 30 mais recentes; falhas vão para `backup_erros.log`.

O `.zip` **não é criptografado** e contém CPF, RG e senhas de aparelhos. Não compartilhe a pasta do Drive e use verificação em duas etapas.

**Restaurar:** feche o sistema, abra o `.zip` e copie `dmcell.db` para `dados\` e a pasta `uploads` para `dmcell_sistema\`, substituindo.

## Começar a usar de verdade
O sistema vem com cadastros fictícios (nomes com "TESTE"). Execute **`zerar_testes.bat`** para começar do zero em `DM-000001`; os dados anteriores vão para a pasta `antigos`.
Em *Configurações*, preencha CPF/CNPJ, endereço e telefone: eles saem na OS e no termo.

## Regras do sistema
- **Consumidor final + software, híbrido, FRP ou MDM:** só imprime com CPF, RG, IMEI, consulta e comprovante. Só vai para a bancada com IMEI *sem restrição* e termo emitido com os dados atuais.
- **IMEI com restrição:** execução bloqueada para qualquer cliente.
- **Termo emitido não muda.** Se cliente, IMEI ou aparelho mudar, o sistema pede nova versão e guarda a antiga.
- **Recusado/Devolvido** devolve as peças ao estoque. Peça inutilizada deve ser lançada como *Perda*.
- **Peça sem saldo** entra na OS como "sem baixa" e impede marcar *Pronto*, *Entregue* ou receber.
- **Financeiro:** conta o que foi *recebido*. O custo da peça já é descontado; não lance compra de estoque como despesa. Peça perdida não entra sozinha no custo: lance como despesa.

## Manutenção
```
.venv\Scripts\python app.py --redefinir-senha      esqueci a senha
.venv\Scripts\python -m unittest discover testes   testes (não tocam nos dados reais)
.venv\Scripts\python backup.py --cancelar-agendamento
```
Para atualizar o sistema, substitua os arquivos e **mantenha** `dados`, `uploads` e `config.ini`.
