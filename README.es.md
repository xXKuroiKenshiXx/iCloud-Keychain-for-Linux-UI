<p align="center">
  <img src="icp/gui/qml/icon-dark.svg" width="96" alt="iCloud Keychain for Linux UI">
</p>

<h1 align="center">iCloud Keychain for Linux UI</h1>

<p align="center">
  Tus contraseñas de iCloud en Linux, en una app de escritorio con estilo Liquid Glass.<br>
  Inicia sesión, únete a tu llavero y mira, copia y autocompleta tus contraseñas, códigos y redes Wi-Fi.<br>
  Fork de <a href="https://github.com/Sank6/iCloud-Keychain-for-Linux">Sank6/iCloud-Keychain-for-Linux</a> con una interfaz Qt Quick para su motor <code>icp</code>.
</p>

<p align="center">
  <a href="https://github.com/xXKuroiKenshiXx/iCloud-Keychain-for-Linux-UI/releases/latest"><b>Descargar</b></a> ·
  <a href="README.md"><b>English</b></a>
</p>

<p align="center">
  <a href="docs/demo.mp4"><img src="docs/demo.webp" width="860" alt="Inicio de sesión, lista de contraseñas, QR de Wi-Fi, modo claro y oscuro, y Ajustes"></a>
</p>

<p align="center">
  <sub>Grabación real de la app con datos inventados · <a href="docs/demo.mp4">ver en MP4</a></sub>
</p>

Cliente **no oficial** del llavero de iCloud. Iniciás sesión con tu cuenta de Apple, la
computadora se registra como uno más de tus dispositivos Apple y descarga tus contraseñas a una
bóveda cifrada local. Una extensión del navegador las completa por vos, como la app Contraseñas
de un Mac o iPhone. Es un proyecto de ingeniería inversa y **no tiene relación con Apple**.

> No está probado con la Protección avanzada de datos activada. No abuses de los intentos de
> recuperación (código de desbloqueo).

## Descarga

Cada [release](../../releases) incluye `iCloud-Keychain-x86_64.AppImage`, que trae Python, Qt y
el motor:

```
chmod +x iCloud-Keychain-x86_64.AppImage
ICP_ANISETTE_URL=http://127.0.0.1:6969 ./iCloud-Keychain-x86_64.AppImage          # ventana
ICP_ANISETTE_URL=http://127.0.0.1:6969 ./iCloud-Keychain-x86_64.AppImage --cli status
```

Al abrirlo ofrece agregarse a tu menú de aplicaciones (se copia a `~/Applications` y crea
la entrada con su ícono; desde Ajustes se puede quitar).

**Debian, Ubuntu y derivadas** pueden instalar en cambio `icloud-keychain_<versión>_amd64.deb`
de la misma release (`sudo apt install ./icloud-keychain_*_amd64.deb`); en **Arch** se arma con
`packaging/arch/PKGBUILD` (`makepkg -si`). Ambos instalan en `/opt/icloud-keychain`, agregan los
comandos `icloud-keychain` e `icp` y la entrada del menú, y ponen el complemento de
autocompletado en la carpeta de complementos del sistema de Firefox para que no lo borre.

**Sistemas compatibles:** Linux x86 de 64 bits con glibc 2.34 o más nuevo: Ubuntu 22.04+,
Debian 12+, Fedora 35+, Linux Mint 21+, Arch, Manjaro y openSUSE Tumbleweed. Alpine (musl) y
equipos ARM no son compatibles con el AppImage; ahí se usa desde el código fuente. La ventana
funciona en Wayland y en X11.

**Idiomas:** English, Español, Português, Français, Deutsch, Italiano, 中文（简体）, Русский y Українська. Usa el idioma del
sistema y, si no está disponible, inglés. Se cambia en Ajustes → Idioma.

## Qué necesitás: un servicio de anisette

**La forma fácil:** abrí la app. Si no hay un servicio de anisette respondiendo, aparece un
asistente que revisa las herramientas necesarias (y te muestra el único comando para instalarlas
en tu distribución), encuentra o te pide la carpeta `iCloud` de iCloud para Windows 15.10.39,
descarga la versión revisada de Anisette-on-Wine, la compila, registra la computadora con Apple e
inicia el servicio. También puede compilar **anisette-rs** de forma nativa (versión fijada,
Rust instalado con rustup si hace falta y una identidad de Windows aleatoria y privada) o correr
**anisette-v3-server** en Podman o Docker (imagen fijada, solo en tu PC). Desde ahí la app lo
inicia sola. En Ajustes → Servicio de anisette →
Configurar… se vuelve a abrir, y también acepta la dirección de un servicio que ya tengas.

**La forma manual:** ejecutá uno de estos y configurá `ICP_ANISETTE_URL`:

Apple identifica cada dispositivo con unos encabezados llamados *anisette*. Hace falta un
servicio que los genere:

- [Anisette-on-Wine](https://github.com/Sank6/Anisette-on-Wine): corre las librerías de iCloud
  para Windows en tu computadora con Wine. Es con el que se probó este fork. Necesita la carpeta
  `iCloud` de iCloud para Windows 15.10.39 (Microsoft Store), que no se puede redistribuir.
- [anisette-rs](https://github.com/Sank6/anisette-rs): nativo de Linux, recomendado por el
  proyecto original.
- [omnisette-server](https://github.com/SideStore/omnisette-server): usa librerías del APK de
  Apple Music para Android; se puede correr localmente (también con Docker).

**Qué ve ese servicio.** `icp` solo le hace dos pedidos `GET` vacíos y recibe encabezados del
dispositivo. Tu cuenta, tu contraseña, los códigos de verificación, el código de desbloqueo y tus
contraseñas **nunca** pasan por él: Apple verifica la contraseña con SRP y el llavero se
descifra en tu computadora. Un servidor remoto sí ve tu IP y cuándo iniciás sesión, y uno
malicioso podría darte una identidad rota; por eso conviene uno que corra en tu propia máquina.

```
export ICP_ANISETTE_URL="http://127.0.0.1:6969"
```

## Instalación desde el código

```
python3 -m venv .venv && .venv/bin/pip install -e '.[gui]'
.venv/bin/icp-gui        # ventana
.venv/bin/icp --help     # línea de comandos
```

## Usar la app


1. **Cuenta:** correo y contraseña de tu cuenta de Apple.
2. **Código:** el código de seis dígitos que Apple muestra en tu iPhone, iPad o Mac. Solo se
   pide si esta computadora todavía no está verificada.
3. **Dispositivo:** elegí el dispositivo cuyo código de desbloqueo conocés.
4. **Código de desbloqueo:** el PIN o la contraseña con la que desbloqueás ese dispositivo. No es
   la contraseña de tu cuenta ni el código de seis dígitos. Cada error gasta uno de unos diez
   intentos; con el último, Apple borra para siempre ese registro de recuperación. Una entrada
   correcta es segura.

**Cerrar sesión…** en Cuenta de Apple deja la computadora en tu llavero (el próximo inicio solo
pide tu contraseña de Apple) o la quita por completo (pedirá de nuevo un código de desbloqueo).
Las redes Wi-Fi muestran un código QR para conectar otro teléfono.
La sección Seguridad marca en rojo las contraseñas poco seguras y reutilizadas, calculadas en esta
computadora como lo hace la app Contraseñas de Apple; no se envía nada a ningún lado.
**Grupos compartidos** lista los accesos que te compartieron, y **Ocultar mi correo** muestra las
direcciones guardadas por `icp show` o `icp sync` (la ventana nunca inicia sesión en la web para eso).
Una red Wi-Fi también se puede guardar en NetworkManager con **Guardar en esta computadora**.

Las contraseñas copiadas no aparecen en el historial del portapapeles de KDE y se borran a los 10,
30, 60 o 90 segundos (Ajustes), o al cerrar la ventana. La búsqueda cubre nombres, sitios,
usuarios, grupos y notas, nunca contraseñas. La lista se recarga sola cuando una sincronización
desde el navegador o la terminal actualiza la bóveda, y **Abrir al iniciar sesión** abre la
ventana con tu sesión. Teclado: **Ctrl+F** buscar, **Ctrl+C** copiar la contraseña, **Ctrl+B** el
usuario, **Ctrl+T** el código, **Ctrl+R** sincronizar. Varias de estas ideas vienen de
[icp-gui](https://github.com/Mrarthtato/icp-gui) de Arthur Lee (MIT).

Después la bóveda se abre sola al iniciar la app y el botón redondo de **sincronizar** la
actualiza. En **Ajustes** están el idioma, los íconos de los sitios y una consola de depuración
que muestra cada paso del motor.

La barra sobre la lista ordena por sitio web, título, fecha de edición o de creación
(ascendente o descendente), y su menú **Más** genera una contraseña segura
(`xxxxxx-xxxxxx-xxxxxx`, con una fuente aleatoria criptográfica) o exporta todas las contraseñas
a un CSV con las mismas columnas que usa Apple (el archivo queda legible solo por vos). La barra
lateral puede ser completa o compacta y se oculta con el botón de la barra; la apariencia
sigue al sistema o queda en claro u oscuro, y en Ajustes se pueden apagar todas las
animaciones y efectos. Agregar, editar, eliminar e importar contraseñas todavía no está
disponible: el motor solo lee el llavero.

¿Preferís la terminal? Todo se puede hacer también con comandos `icp`: ver
[docs/CLI.md](docs/CLI.md) (en inglés).

## Íconos de los sitios

Los íconos y nombres se descargan **directamente de cada sitio** guardado (solo HTTPS con
certificado válido, solo direcciones públicas, con límite de tamaño), se vuelven a codificar como
PNG y se guardan cifrados en `~/.config/icp/icons` con nombres de archivo que no revelan los
sitios. Se cargan solo para las filas visibles. Podés apagarlo en Ajustes o poner un ícono a mano
con **Cambiar ícono…**.

## Extensión del navegador

La carpeta `extension/` funciona en navegadores Chromium y Firefox. Seguí la sección *Set up the browser extension* del
[README en inglés](README.md#browser-extension) y ejecutá `host/install.sh`.

### Configurarla desde la app

Abrí **Navegadores** en la barra lateral. Muestra los navegadores de esta computadora (Firefox,
Zen, LibreWolf, Floorp, Waterfox, Chrome, Chromium, Brave, Edge, Vivaldi, Opera, Helium, Thorium,
también en Flatpak o Snap) y, atenuados, los compatibles que no están instalados. Hacé clic en
**Conectar** al lado de uno y agregá la extensión:

- **Navegadores basados en Chromium:** solo aceptan una extensión no publicada desde su página
  de extensiones. **Instalar extensión** abre el navegador y copia la dirección de esa página;
  **Copiar carpeta** copia la carpeta a elegir con el modo de desarrollador y Cargar descomprimida.
- **Derivados de Firefox y Firefox Developer/Nightly:** **Mantener instalada** apaga la
  verificación de firmas en cada perfil y después **Instalar extensión** abre el aviso de
  instalación. Eso deja instalar cualquier complemento sin firmar, así que solo agregá archivos
  de confianza.
- **Firefox de tu distribución** (Arch, Debian…): carga complementos sin firmar desde su carpeta
  del sistema. Los paquetes .deb y de Arch lo ponen ahí; con el AppImage, **Mantener instalada**
  lo copia pidiendo tu contraseña. Reiniciá Firefox y permití el complemento.
- **Firefox de Mozilla** (su descarga oficial y el Snap de Ubuntu): solo conserva complementos
  firmados por Mozilla, así que ahí la extensión es temporal y se borra al cerrarlo.

### Vinculación

Como iCloud Passwords en Windows, la extensión pide un código de seis dígitos la primera vez y
la app lo muestra sola en una ventana (o hacé clic en **Mostrar código** en **Navegadores**). El
código dura dos minutos y cinco intentos; después cada navegador guarda su propia clave y
aparece en **Navegadores vinculados**, donde **Quitar** lo desvincula. Hasta vincularlo, el host
nativo no le da ninguna contraseña.

## Editar y agregar contraseñas (experimental)

Elegí una contraseña y hacé clic en **Editar** para cambiar su título, sitio web, nombre de
usuario, contraseña o notas, o para eliminarla; **Más › Nueva contraseña…** agrega una. El cambio
va al llavero de iCloud y por lo tanto a todos tus dispositivos. Guardar hace primero una prueba:
arma los registros nuevos, los cifra, los vuelve a descifrar y los compara en esta computadora
sin enviar nada, y una confirmación muestra qué cambiaría. Solo **Guardar en iCloud** lo envía.

El código de escritura es de Baaasty, de las propuestas cerradas
[#18](https://github.com/Sank6/iCloud-Keychain-for-Linux/pull/18) y
[#19](https://github.com/Sank6/iCloud-Keychain-for-Linux/pull/19) (MIT). Guarda una copia cifrada
de cada registro antes de cambiarlo (`icp restore <uuid> --apply`), Apple rechaza el cambio si
otro dispositivo lo modificó un momento antes, eliminar manda a Eliminados recientemente, y
cualquier error bloquea las escrituras hasta `icp write-state --clear`. El formato de Apple no es
público: probalo primero con una contraseña creada para eso. Los grupos compartidos, las redes
Wi-Fi y Ocultar mi correo siguen siendo de solo lectura.

## Seguridad

- La ventana no tiene acceso a la red propio; solo se conectan el motor y, si está activado, la
  descarga de íconos.
- Todo texto que viene de la bóveda se muestra como texto plano.
- Los archivos se crean solo legibles por vos (`umask 077`), no se generan volcados de memoria,
  el portapapeles se borra a los 30 segundos y las contraseñas reveladas se vuelven a ocultar a
  los 20 segundos.
- La consola de depuración enmascara tu cuenta y nunca registra contraseñas, códigos ni el código
  de desbloqueo.
- `icp` guarda tu contraseña de Apple cifrada para renovar la sesión sin pedirla. La llave queda
  en el llavero del sistema (GNOME Keyring o KWallet) o, si no hay, en `~/.config/icp/master.key`
  con permisos `0600`.

## Créditos

Basado en [Sank6/iCloud-Keychain-for-Linux](https://github.com/Sank6/iCloud-Keychain-for-Linux)
(MIT). Ver el [README en inglés](README.md#credits) para el detalle de créditos y licencias.
