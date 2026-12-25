import os
from datetime import datetime
import aiosqlite
import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

# --- KONFIGURACJA (.env) ---
load_dotenv()

TOKEN = os.getenv("DISCORD_TOKEN")
DB_NAME = os.getenv("DB_NAME", "weryfikacja.db")
ENV_ROLE_ID_RAW = os.getenv("VERIFY_ROLE_ID", "").strip()

if not TOKEN:
    raise ValueError("Brak DISCORD_TOKEN w pliku .env!")

ENV_ROLE_ID: int | None = None
if ENV_ROLE_ID_RAW:
    try:
        ENV_ROLE_ID = int(ENV_ROLE_ID_RAW)
    except ValueError:
        raise ValueError("VERIFY_ROLE_ID w pliku .env musi być liczbą (ID roli)!")

intents = discord.Intents.default()
intents.members = True


class VerifyView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Zweryfikuj się",
        style=discord.ButtonStyle.success,  # Zielony przycisk
        emoji="✅",
        custom_id="verify_panel_green_btn_v1",
    )
    async def verify_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message(
                "Ten przycisk działa tylko na serwerze.", ephemeral=True
            )
            return

        role_id: int | None = None

        async with aiosqlite.connect(DB_NAME) as db:
            async with db.execute(
                "SELECT role_id FROM guild_config WHERE guild_id = ?",
                (interaction.guild.id,),
            ) as cursor:
                row = await cursor.fetchone()
                if row and row[0]:
                    role_id = int(row[0])

            # Fallback do roli z .env, jeśli serwer nie ma jeszcze wpisu w SQL
            if role_id is None:
                role_id = ENV_ROLE_ID

            if role_id is None:
                await interaction.response.send_message(
                    "❌ Nie skonfigurowano roli weryfikacyjnej (`VERIFY_ROLE_ID` w `.env` lub `/setup_weryfikacja`).",
                    ephemeral=True,
                )
                return

            role = interaction.guild.get_role(role_id)
            if not role:
                await interaction.response.send_message(
                    "❌ Rola o podanym ID nie istnieje na tym serwerze.",
                    ephemeral=True,
                )
                return

            if role in interaction.user.roles:
                await interaction.response.send_message(
                    f"✨ Masz już rolę **{role.name}** — konto jest zweryfikowane.",
                    ephemeral=True,
                )
                return

            try:
                await interaction.user.add_roles(
                    role, reason="Weryfikacja przyciskiem przez bota"
                )
                verified_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

                await db.execute(
                    """
                    INSERT OR REPLACE INTO verified_users (user_id, guild_id, role_id, verified_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (interaction.user.id, interaction.guild.id, role.id, verified_at),
                )
                await db.commit()

                confirm_embed = discord.Embed(
                    title="✅ Weryfikacja zakończona",
                    description=(
                        f"Witaj na **{interaction.guild.name}**!\n"
                        f"Nadano Ci rolę {role.mention} i odblokowano dostęp do kanałów."
                    ),
                    color=0x2ECC71,
                    timestamp=datetime.now(),
                )
                confirm_embed.set_footer(text="System weryfikacji • SQLite")
                await interaction.response.send_message(embed=confirm_embed, ephemeral=True)

            except discord.Forbidden:
                await interaction.response.send_message(
                    "❌ Brak uprawnień: przesuń rolę bota **wyżej** niż rolę weryfikacyjną w ustawieniach serwera.",
                    ephemeral=True,
                )


class VerificationBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=intents)

    async def setup_hook(self):
        async with aiosqlite.connect(DB_NAME) as db:
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS guild_config (
                    guild_id INTEGER PRIMARY KEY,
                    role_id INTEGER NOT NULL
                )
                """
            )
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS verified_users (
                    user_id INTEGER NOT NULL,
                    guild_id INTEGER NOT NULL,
                    role_id INTEGER NOT NULL,
                    verified_at TEXT NOT NULL,
                    PRIMARY KEY (user_id, guild_id)
                )
                """
            )
            # Jeśli podano VERIFY_ROLE_ID w .env, zapisz jako domyślną dla znanych serwerów przy starcie
            await db.commit()

        self.add_view(VerifyView())
        await self.tree.sync()

    async def on_ready(self):
        if ENV_ROLE_ID:
            async with aiosqlite.connect(DB_NAME) as db:
                for guild in self.guilds:
                    await db.execute(
                        """
                        INSERT OR IGNORE INTO guild_config (guild_id, role_id)
                        VALUES (?, ?)
                        """,
                        (guild.id, ENV_ROLE_ID),
                    )
                await db.commit()
        print(f"Zalogowano jako {self.user} (ID: {self.user.id})")


bot = VerificationBot()


def build_verify_embed(guild: discord.Guild, role: discord.Role | None) -> discord.Embed:
    role_text = role.mention if role else "skonfigurowana przez administrację"
    embed = discord.Embed(
        title="🛡️ Weryfikacja dostępu",
        description=(
            f"Witaj na serwerze **{guild.name}**!\n"
            "Aby zobaczyć wszystkie kanały i brać udział w rozmowach, potwierdź swoje konto."
        ),
        color=0x2ECC71,
    )
    embed.add_field(
        name="📋 Co zyskujesz?",
        value=(
            f"• Rolę {role_text}\n"
            "• Dostęp do kanałów tekstowych i głosowych\n"
            "• Zapis statusu w bazie serwera"
        ),
        inline=False,
    )
    embed.add_field(
        name="📌 Zasady",
        value="Klikając przycisk na dole, akceptujesz regulamin serwera oraz zasady Discorda.",
        inline=False,
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.set_footer(text="Kliknij zielony przycisk poniżej, aby się zweryfikować")
    return embed


@bot.tree.command(
    name="setup_weryfikacja",
    description="Wysyła estetyczny panel weryfikacyjny z zielonym przyciskiem.",
)
@app_commands.checks.has_permissions(administrator=True)
@app_commands.describe(rola="Opcjonalnie: nadpisuje rolę z .env dla tego serwera")
async def setup_weryfikacja(
    interaction: discord.Interaction, rola: discord.Role | None = None
):
    if not interaction.guild or not interaction.channel:
        return

    target_role = rola
    if target_role is None and ENV_ROLE_ID:
        target_role = interaction.guild.get_role(ENV_ROLE_ID)

    if target_role is None:
        async with aiosqlite.connect(DB_NAME) as db:
            async with db.execute(
                "SELECT role_id FROM guild_config WHERE guild_id = ?",
                (interaction.guild.id,),
            ) as cursor:
                row = await cursor.fetchone()
                if row:
                    target_role = interaction.guild.get_role(int(row[0]))

    if target_role is None:
        await interaction.response.send_message(
            "❌ Podaj rolę w komendzie albo ustaw `VERIFY_ROLE_ID` w pliku `.env`.",
            ephemeral=True,
        )
        return

    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            """
            INSERT OR REPLACE INTO guild_config (guild_id, role_id)
            VALUES (?, ?)
            """,
            (interaction.guild.id, target_role.id),
        )
        await db.commit()

    embed = build_verify_embed(interaction.guild, target_role)
    await interaction.channel.send(embed=embed, view=VerifyView())
    await interaction.response.send_message(
        f"✅ Panel wysłany. Aktywna rola: {target_role.mention}", ephemeral=True
    )


@bot.tree.command(
    name="status_weryfikacji",
    description="Sprawdza statystyki weryfikacji zapisane w SQL.",
)
@app_commands.checks.has_permissions(administrator=True)
async def status_weryfikacji(interaction: discord.Interaction):
    if not interaction.guild:
        return

    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            "SELECT COUNT(*) FROM verified_users WHERE guild_id = ?",
            (interaction.guild.id,),
        ) as cursor:
            total = (await cursor.fetchone())[0]

        async with db.execute(
            "SELECT role_id FROM guild_config WHERE guild_id = ?",
            (interaction.guild.id,),
        ) as cursor:
            cfg = await cursor.fetchone()

    role_mention = f"<@&{cfg[0]}>" if cfg else "brak"
    embed = discord.Embed(
        title="📊 Statystyki weryfikacji",
        color=0x2ECC71,
    )
    embed.add_field(name="Zweryfikowani (SQL)", value=f"**{total}**", inline=True)
    embed.add_field(name="Rola", value=role_mention, inline=True)
    await interaction.response.send_message(embed=embed, ephemeral=True)


@setup_weryfikacja.error
@status_weryfikacji.error
async def admin_error(
    interaction: discord.Interaction, error: app_commands.AppCommandError
):
    if isinstance(error, app_commands.MissingPermissions):
        await interaction.response.send_message(
            "❌ Ta komenda jest dostępna tylko dla administratorów.", ephemeral=True
        )


bot.run(TOKEN)