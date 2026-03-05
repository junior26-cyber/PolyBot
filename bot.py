import asyncio
import datetime as dt
import math
import os
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

import discord
from discord.errors import PrivilegedIntentsRequired
from discord.ext import commands
from dotenv import load_dotenv


load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN")

if not TOKEN:
    raise RuntimeError("DISCORD_TOKEN manquant. Ajoutez-le dans votre fichier .env.")


def env_flag(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


intents = discord.Intents.default()
intents.message_content = env_flag("DISCORD_INTENT_MESSAGE_CONTENT", default=False)
intents.members = env_flag("DISCORD_INTENT_MEMBERS", default=False)
intents.reactions = True

bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)

# Stockage en memoire
scores: Dict[int, int] = defaultdict(int)
# user_id -> {"date": date, "total": int}
daily_donations: Dict[int, Dict[str, object]] = {}
# user_id -> [(timestamp, message), ...]
message_history: Dict[int, List[Tuple[float, discord.Message]]] = defaultdict(list)

SPAM_WINDOW_SECONDS = 10
SPAM_THRESHOLD = 5
DAILY_DONATION_CAP = 200


@bot.event
async def on_ready() -> None:
    print(f"Bot connecte en tant que {bot.user}")


@bot.command(name="ping")
async def ping(ctx: commands.Context) -> None:
    latency_ms = round(bot.latency * 1000)
    await ctx.send(f"Pong! ({latency_ms}ms)")


@bot.command(name="bonjour")
async def bonjour(ctx: commands.Context, prenom: Optional[str] = None) -> None:
    nom = prenom or ctx.author.display_name
    await ctx.send(f"Bonjour {nom}, bienvenue sur le serveur !")


@bot.command(name="aide")
async def aide(ctx: commands.Context) -> None:
    embed = discord.Embed(
        title="Commandes disponibles",
        description="Liste des commandes de PolyBot",
        color=discord.Color.blue(),
    )
    embed.add_field(name="!ping", value="Affiche la latence du bot.", inline=False)
    embed.add_field(name="!bonjour <prenom>", value="Souhaite la bienvenue.", inline=False)
    embed.add_field(name="!serveur", value="Infos sur le serveur.", inline=False)
    embed.add_field(
        name="!points [@membre]",
        value="Affiche vos points ou ceux du membre mentionne.",
        inline=False,
    )
    embed.add_field(
        name="!donner @membre montant",
        value="Transfere des points selon les regles (ex: !donner @membre 10).",
        inline=False,
    )
    embed.add_field(name="!top", value="Top 5 des membres par points.", inline=False)
    embed.add_field(
        name="!mute @membre <duree_minutes>",
        value="Mute temporairement un membre (permission requise).",
        inline=False,
    )
    await ctx.send(embed=embed)


@bot.command(name="serveur", aliases=["server", "infoserveur"])
async def serveur(ctx: commands.Context) -> None:
    guild = ctx.guild
    if guild is None:
        await ctx.send("Cette commande doit etre utilisee dans un serveur.")
        return

    creation = guild.created_at.strftime("%d/%m/%Y")
    membres = guild.member_count if guild.member_count is not None else "Inconnu"
    nb_salons_textes = len(guild.text_channels)
    nb_salons_vocaux = len(guild.voice_channels)
    await ctx.send(
        f"Serveur: {guild.name}\n"
        f"Membres: {membres}\n"
        f"Salons texte: {nb_salons_textes}\n"
        f"Salons vocaux: {nb_salons_vocaux}\n"
        f"Date de creation: {creation}"
    )


@bot.command(name="points")
async def points_command(
    ctx: commands.Context, membre: Optional[discord.Member] = None
) -> None:
    target = membre or ctx.author
    points = scores[target.id]
    await ctx.send(f"{target.mention} a {points} points.")


@bot.command(name="donner")
async def donner(ctx: commands.Context, membre: discord.Member, montant_input: str) -> None:
    expediteur = ctx.author
    if not isinstance(expediteur, discord.Member):
        await ctx.send("Commande invalide hors serveur.")
        return

    if membre.id == expediteur.id:
        await ctx.send("Vous ne pouvez pas vous donner des points a vous-meme.")
        return

    montant_str = montant_input.strip()
    if montant_str.startswith("<") and montant_str.endswith(">"):
        montant_str = montant_str[1:-1].strip()

    try:
        montant = int(montant_str)
    except ValueError:
        await ctx.send("Montant invalide: utilisez un entier positif (ex: 10).")
        return

    # Regle 1 - Validation
    if montant <= 0:
        await ctx.send("Montant invalide: il doit etre un entier strictement positif.")
        return

    solde_expediteur = scores[expediteur.id]

    # Regle 2 - Verification du solde
    if solde_expediteur < montant:
        await ctx.send(f"Solde insuffisant. Vous avez {solde_expediteur} points.")
        return

    # Regle 4 - Plafond journalier UTC
    today_utc = dt.datetime.now(dt.timezone.utc).date()
    tracking = daily_donations.get(expediteur.id)
    if tracking is None or tracking["date"] != today_utc:
        tracking = {"date": today_utc, "total": 0}
        daily_donations[expediteur.id] = tracking

    used_today = int(tracking["total"])
    if used_today + montant > DAILY_DONATION_CAP:
        await ctx.send(
            f"Plafond journalier depasse: max {DAILY_DONATION_CAP} points/jour (UTC). "
            f"Deja donnes aujourd'hui: {used_today}."
        )
        return

    # Regle 3 - Bonus de generosite
    bonus_applique = False
    points_recus = montant
    if montant > (solde_expediteur * 0.5):
        points_recus = math.floor(montant * 1.5)
        bonus_applique = True

    scores[expediteur.id] -= montant
    scores[membre.id] += points_recus
    tracking["total"] = used_today + montant

    if bonus_applique:
        await ctx.send(
            f"{expediteur.mention} a donne {montant} points a {membre.mention}. "
            f"Bonus applique: {points_recus} points credites."
        )
    else:
        await ctx.send(f"{expediteur.mention} a donne {montant} points a {membre.mention}.")


@bot.command(name="top")
async def top(ctx: commands.Context) -> None:
    classement = [(user_id, pts) for user_id, pts in scores.items() if pts > 0]
    classement.sort(key=lambda item: (-item[1], item[0]))
    top5 = classement[:5]

    if not top5:
        await ctx.send("Aucun membre avec des points pour le moment.")
        return

    lines = [f"{index}. <@{user_id}> - {pts} points" for index, (user_id, pts) in enumerate(top5, start=1)]
    await ctx.send("Classement:\n" + "\n".join(lines))


@bot.command(name="mute")
async def mute(ctx: commands.Context, membre: discord.Member, duree_en_minutes: int) -> None:
    auteur = ctx.author
    if not isinstance(auteur, discord.Member):
        await ctx.send("Commande invalide hors serveur.")
        return

    if not auteur.guild_permissions.manage_messages:
        await ctx.send("Vous n'avez pas les permissions necessaires.")
        return

    if duree_en_minutes <= 0:
        await ctx.send("La duree doit etre un entier strictement positif.")
        return

    guild = ctx.guild
    if guild is None:
        await ctx.send("Cette commande doit etre utilisee dans un serveur.")
        return

    mute_role = discord.utils.get(guild.roles, name="Mute")
    if mute_role is None:
        await ctx.send("Role 'Mute' introuvable sur le serveur.")
        return

    await membre.add_roles(mute_role, reason=f"Mute {duree_en_minutes} min par {auteur}")
    await ctx.send(f"{membre.mention} a ete mute pour {duree_en_minutes} minute(s).")

    await asyncio.sleep(duree_en_minutes * 60)
    if mute_role in membre.roles:
        await membre.remove_roles(mute_role, reason="Fin de mute automatique")
        await ctx.send(f"{membre.mention} a ete demute automatiquement.")


@bot.event
async def on_member_join(member: discord.Member) -> None:
    scores[member.id] += 10

    channel = discord.utils.find(
        lambda c: isinstance(c, discord.TextChannel) and c.name.lower() == "bienvenue",
        member.guild.channels,
    )

    if channel is None:
        print(f"Canal 'bienvenue' introuvable sur {member.guild.name}.")
        return

    await channel.send(f"Bienvenue {member.mention} ! Tu commences avec 10 points.")


@bot.event
async def on_message(message: discord.Message) -> None:
    if message.author.bot:
        return

    if isinstance(message.author, discord.Member):
        now_ts = message.created_at.timestamp()
        user_id = message.author.id
        history = message_history[user_id]

        history = [(ts, msg) for ts, msg in history if now_ts - ts <= SPAM_WINDOW_SECONDS]
        history.append((now_ts, message))
        message_history[user_id] = history

        if len(history) >= SPAM_THRESHOLD:
            for _, msg in history:
                try:
                    await msg.delete()
                except discord.HTTPException:
                    pass

            await message.channel.send(
                f"⚠ Attention {message.author.mention}, vous envoyez des messages trop rapidement !"
            )
            message_history[user_id] = []

    await bot.process_commands(message)


@bot.event
async def on_command_error(ctx: commands.Context, error: commands.CommandError) -> None:
    if isinstance(error, commands.MissingRequiredArgument):
        await ctx.send(f"Argument manquant: `{error.param.name}`.")
        return
    if isinstance(error, commands.BadArgument):
        await ctx.send("Argument invalide. Verifiez le format de la commande.")
        return
    if isinstance(error, commands.CommandNotFound):
        return
    if isinstance(error, commands.CommandInvokeError):
        await ctx.send("La commande a echoue pendant l'execution.")
        print(f"Erreur commande {ctx.command}: {error.original!r}")
        return
    raise error


try:
    bot.run(TOKEN)
except PrivilegedIntentsRequired as exc:
    print(
        "Erreur: intents privilegies refuses par Discord.\n"
        "Activez les intents demandes dans le Developer Portal:\n"
        "https://discord.com/developers/applications\n"
        "- DISCORD_INTENT_MESSAGE_CONTENT=true requiert 'Message Content Intent'\n"
        "- DISCORD_INTENT_MEMBERS=true requiert 'Server Members Intent'\n"
        f"Shard ID: {exc.shard_id}"
    )
