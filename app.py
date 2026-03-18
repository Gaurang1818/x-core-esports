"""
X-CORE Esports Management System v2.0
Full-stack Flask application — production-ready
"""

from flask import Flask, render_template, redirect, url_for, flash, request, abort, jsonify
from flask_sqlalchemy import SQLAlchemy
from flask_login import (
    LoginManager, UserMixin, login_user, login_required,
    logout_user, current_user
)
from werkzeug.security import generate_password_hash, check_password_hash
from functools import wraps
from datetime import datetime
import os

# ---------------------------------------------------------------------------
# App & Config
# ---------------------------------------------------------------------------
app = Flask(__name__)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'xcore-super-secret-key-2024')
db_url = os.environ.get('DATABASE_URL', 'sqlite:///xcore.db')
# Render.com uses postgres://, SQLAlchemy needs postgresql://
if db_url.startswith('postgres://'):
    db_url = db_url.replace('postgres://', 'postgresql://', 1)
app.config['SQLALCHEMY_DATABASE_URI'] = db_url
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['ADMIN_SECRET'] = os.environ.get('ADMIN_SECRET', 'XCORE-ADMIN-2024')

db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = 'player_login'
login_manager.login_message = 'Please log in to access this page.'
login_manager.login_message_category = 'warning'

# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------

# Many-to-many: players <-> tournaments
tournament_registrations = db.Table(
    'tournament_registrations',
    db.Column('user_id',       db.Integer, db.ForeignKey('users.id'),       primary_key=True),
    db.Column('tournament_id', db.Integer, db.ForeignKey('tournaments.id'), primary_key=True),
)


class User(db.Model, UserMixin):
    __tablename__ = 'users'

    id         = db.Column(db.Integer, primary_key=True)
    username   = db.Column(db.String(80),  unique=True, nullable=False)
    email      = db.Column(db.String(120), unique=True, nullable=False)
    password   = db.Column(db.String(256), nullable=False)
    role       = db.Column(db.String(20),  nullable=False, default='player')

    # Player-specific
    game_tag   = db.Column(db.String(80),  nullable=True)
    rank       = db.Column(db.String(50),  nullable=True, default='Unranked')
    team       = db.Column(db.String(80),  nullable=True)
    bio        = db.Column(db.Text,        nullable=True)
    wins       = db.Column(db.Integer,     default=0)
    losses     = db.Column(db.Integer,     default=0)
    avatar_url = db.Column(db.String(256), nullable=True)
    created_at = db.Column(db.DateTime,    default=datetime.utcnow)

    # Relationships
    matches_as_p1  = db.relationship('Match', foreign_keys='Match.player1_id', backref='player1', lazy='dynamic')
    matches_as_p2  = db.relationship('Match', foreign_keys='Match.player2_id', backref='player2', lazy='dynamic')
    matches_won    = db.relationship('Match', foreign_keys='Match.winner_id',  backref='winner',  lazy='dynamic')
    tournaments_reg = db.relationship('Tournament', secondary=tournament_registrations, back_populates='registered_players')

    def set_password(self, raw: str):
        self.password = generate_password_hash(raw)

    def check_password(self, raw: str) -> bool:
        return check_password_hash(self.password, raw)

    @property
    def is_admin(self) -> bool:
        return self.role == 'admin'

    @property
    def win_rate(self) -> float:
        total = (self.wins or 0) + (self.losses or 0)
        return round((self.wins / total) * 100, 1) if total else 0.0

    @property
    def total_games(self) -> int:
        return (self.wins or 0) + (self.losses or 0)

    def get_matches(self, limit=10):
        from sqlalchemy import or_
        return Match.query.filter(
            or_(Match.player1_id == self.id, Match.player2_id == self.id)
        ).order_by(Match.played_at.desc()).limit(limit).all()

    def __repr__(self):
        return f'<User {self.username} [{self.role}]>'


class Tournament(db.Model):
    __tablename__ = 'tournaments'

    id          = db.Column(db.Integer,  primary_key=True)
    name        = db.Column(db.String(120), nullable=False)
    game        = db.Column(db.String(80),  nullable=False)
    description = db.Column(db.Text,        nullable=True)
    prize_pool  = db.Column(db.String(50),  nullable=True, default='$0')
    status      = db.Column(db.String(20),  nullable=False, default='upcoming')  # upcoming|ongoing|completed
    max_players = db.Column(db.Integer,     default=32)
    start_date  = db.Column(db.DateTime,    nullable=True)
    created_at  = db.Column(db.DateTime,    default=datetime.utcnow)

    matches            = db.relationship('Match', backref='tournament', lazy='dynamic', cascade='all, delete-orphan')
    registered_players = db.relationship('User', secondary=tournament_registrations, back_populates='tournaments_reg')

    @property
    def registered_count(self):
        return len(self.registered_players)

    @property
    def spots_left(self):
        return max(0, self.max_players - self.registered_count)

    def __repr__(self):
        return f'<Tournament {self.name}>'


class Match(db.Model):
    __tablename__ = 'matches'

    id            = db.Column(db.Integer, primary_key=True)
    tournament_id = db.Column(db.Integer, db.ForeignKey('tournaments.id'), nullable=False)
    player1_id    = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    player2_id    = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    winner_id     = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    score_p1      = db.Column(db.Integer, default=0)
    score_p2      = db.Column(db.Integer, default=0)
    round_name    = db.Column(db.String(50), nullable=True, default='Group Stage')
    played_at     = db.Column(db.DateTime, default=datetime.utcnow)

    def result_for(self, user_id):
        if self.winner_id is None:
            return 'pending'
        return 'win' if self.winner_id == user_id else 'loss'

    def opponent_of(self, user_id):
        return self.player2 if self.player1_id == user_id else self.player1

    def __repr__(self):
        return f'<Match {self.player1_id} vs {self.player2_id}>'


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


# ---------------------------------------------------------------------------
# Access-control decorators
# ---------------------------------------------------------------------------

def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_admin:
            flash('Administrator access required.', 'danger')
            return redirect(url_for('admin_login'))
        return f(*args, **kwargs)
    return decorated


def player_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated or current_user.is_admin:
            flash('Player access required.', 'danger')
            return redirect(url_for('player_login'))
        return f(*args, **kwargs)
    return decorated


# ---------------------------------------------------------------------------
# Public routes
# ---------------------------------------------------------------------------

@app.route('/')
def index():
    total_players    = User.query.filter_by(role='player').count()
    total_matches    = Match.query.count()
    total_tournaments = Tournament.query.count()
    top_players      = User.query.filter_by(role='player').order_by(User.wins.desc()).limit(3).all()
    open_tournaments = (Tournament.query
                        .filter(Tournament.status.in_(['upcoming', 'ongoing']))
                        .order_by(Tournament.start_date.asc()).limit(3).all())
    return render_template('index.html',
                           total_players=total_players,
                           total_matches=total_matches,
                           total_tournaments=total_tournaments,
                           top_players=top_players,
                           open_tournaments=open_tournaments)


@app.route('/leaderboard')
def leaderboard():
    players = User.query.filter_by(role='player').order_by(User.wins.desc(), User.losses.asc()).all()
    return render_template('leaderboard.html', players=players)


@app.route('/tournaments')
def tournaments_public():
    all_tournaments = Tournament.query.order_by(Tournament.start_date.desc()).all()
    return render_template('tournaments_public.html', tournaments=all_tournaments)


# ---------------------------------------------------------------------------
# JSON API
# ---------------------------------------------------------------------------

@app.route('/api/stats')
def api_stats():
    return jsonify({
        'players':     User.query.filter_by(role='player').count(),
        'tournaments': Tournament.query.count(),
        'matches':     Match.query.count(),
    })


# ---------------------------------------------------------------------------
# Admin Auth
# ---------------------------------------------------------------------------

@app.route('/admin/register', methods=['GET', 'POST'])
def admin_register():
    if current_user.is_authenticated and current_user.is_admin:
        return redirect(url_for('admin_dashboard'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        email    = request.form.get('email', '').strip()
        password = request.form.get('password', '')
        confirm  = request.form.get('confirm_password', '')
        secret   = request.form.get('admin_secret', '')

        if secret != app.config.get('ADMIN_SECRET'):
            flash('Invalid admin secret key.', 'danger')
            return render_template('auth/admin_register.html')
        if password != confirm:
            flash('Passwords do not match.', 'danger')
            return render_template('auth/admin_register.html')
        if User.query.filter((User.username == username) | (User.email == email)).first():
            flash('Username or email already exists.', 'danger')
            return render_template('auth/admin_register.html')

        admin = User(username=username, email=email, role='admin')
        admin.set_password(password)
        db.session.add(admin)
        db.session.commit()
        flash('Admin account created! Please log in.', 'success')
        return redirect(url_for('admin_login'))

    return render_template('auth/admin_register.html')


@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    if current_user.is_authenticated and current_user.is_admin:
        return redirect(url_for('admin_dashboard'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        user = User.query.filter_by(username=username, role='admin').first()
        if user and user.check_password(password):
            login_user(user)
            flash(f'Welcome back, Commander {user.username}!', 'success')
            return redirect(url_for('admin_dashboard'))
        flash('Invalid credentials or not an admin account.', 'danger')

    return render_template('auth/admin_login.html')


# ---------------------------------------------------------------------------
# Player Auth
# ---------------------------------------------------------------------------

@app.route('/player/register', methods=['GET', 'POST'])
def player_register():
    if current_user.is_authenticated and not current_user.is_admin:
        return redirect(url_for('player_dashboard'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        email    = request.form.get('email', '').strip()
        password = request.form.get('password', '')
        confirm  = request.form.get('confirm_password', '')
        game_tag = request.form.get('game_tag', '').strip()

        if password != confirm:
            flash('Passwords do not match.', 'danger')
            return render_template('auth/player_register.html')
        if User.query.filter((User.username == username) | (User.email == email)).first():
            flash('Username or email already exists.', 'danger')
            return render_template('auth/player_register.html')

        player = User(username=username, email=email, role='player', game_tag=game_tag or username)
        player.set_password(password)
        db.session.add(player)
        db.session.commit()
        flash('Account created! You are now part of X-CORE.', 'success')
        return redirect(url_for('player_login'))

    return render_template('auth/player_register.html')


@app.route('/player/login', methods=['GET', 'POST'])
def player_login():
    if current_user.is_authenticated and not current_user.is_admin:
        return redirect(url_for('player_dashboard'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        user = User.query.filter_by(username=username, role='player').first()
        if user and user.check_password(password):
            login_user(user)
            flash(f'Welcome to the arena, {user.username}!', 'success')
            return redirect(url_for('player_dashboard'))
        flash('Invalid credentials or account not found.', 'danger')

    return render_template('auth/player_login.html')


# ---------------------------------------------------------------------------
# Logout
# ---------------------------------------------------------------------------

@app.route('/logout')
@login_required
def logout():
    role = current_user.role
    logout_user()
    flash('You have been logged out.', 'info')
    return redirect(url_for('admin_login') if role == 'admin' else url_for('player_login'))


# ---------------------------------------------------------------------------
# Admin Dashboard
# ---------------------------------------------------------------------------

@app.route('/admin/dashboard')
@login_required
@admin_required
def admin_dashboard():
    total_players     = User.query.filter_by(role='player').count()
    total_admins      = User.query.filter_by(role='admin').count()
    total_matches     = Match.query.count()
    total_tournaments = Tournament.query.count()
    recent_players    = User.query.filter_by(role='player').order_by(User.created_at.desc()).limit(5).all()
    top_players       = User.query.filter_by(role='player').order_by(User.wins.desc()).limit(5).all()
    recent_matches    = Match.query.order_by(Match.played_at.desc()).limit(5).all()
    active_tournaments = (Tournament.query
                          .filter(Tournament.status.in_(['upcoming', 'ongoing']))
                          .order_by(Tournament.start_date.asc()).limit(3).all())

    chart_players = [p.username for p in top_players]
    chart_wins    = [p.wins     for p in top_players]
    chart_losses  = [p.losses   for p in top_players]

    return render_template('admin/dashboard.html',
                           total_players=total_players,
                           total_admins=total_admins,
                           total_matches=total_matches,
                           total_tournaments=total_tournaments,
                           recent_players=recent_players,
                           top_players=top_players,
                           recent_matches=recent_matches,
                           active_tournaments=active_tournaments,
                           chart_players=chart_players,
                           chart_wins=chart_wins,
                           chart_losses=chart_losses)


@app.route('/admin/players')
@login_required
@admin_required
def admin_players():
    search = request.args.get('q', '').strip()
    query  = User.query.filter_by(role='player')
    if search:
        query = query.filter(
            (User.username.ilike(f'%{search}%')) |
            (User.email.ilike(f'%{search}%')) |
            (User.game_tag.ilike(f'%{search}%'))
        )
    players = query.order_by(User.created_at.desc()).all()
    return render_template('admin/players.html', players=players, search=search)


@app.route('/admin/players/view/<int:user_id>')
@login_required
@admin_required
def admin_view_player(user_id):
    player  = db.session.get(User, user_id) or abort(404)
    matches = player.get_matches(20)
    return render_template('admin/view_player.html', player=player, matches=matches)


@app.route('/admin/players/edit/<int:user_id>', methods=['GET', 'POST'])
@login_required
@admin_required
def admin_edit_player(user_id):
    player = db.session.get(User, user_id) or abort(404)
    if player.role == 'admin':
        flash('Cannot edit admin accounts from here.', 'danger')
        return redirect(url_for('admin_players'))

    RANKS = ['Unranked', 'Bronze', 'Silver', 'Gold', 'Platinum', 'Diamond', 'Master', 'Grandmaster']
    if request.method == 'POST':
        player.game_tag   = request.form.get('game_tag', '').strip() or player.game_tag
        player.rank       = request.form.get('rank', player.rank)
        player.team       = request.form.get('team', '').strip()
        player.bio        = request.form.get('bio', '').strip()
        player.wins       = int(request.form.get('wins', 0) or 0)
        player.losses     = int(request.form.get('losses', 0) or 0)
        player.avatar_url = request.form.get('avatar_url', '').strip() or player.avatar_url
        db.session.commit()
        flash(f'Player {player.username} updated successfully.', 'success')
        return redirect(url_for('admin_view_player', user_id=player.id))

    return render_template('admin/edit_player.html', player=player, ranks=RANKS)


@app.route('/admin/players/delete/<int:user_id>', methods=['POST'])
@login_required
@admin_required
def admin_delete_player(user_id):
    player = db.session.get(User, user_id) or abort(404)
    if player.role == 'admin':
        flash('Cannot delete an admin account.', 'danger')
        return redirect(url_for('admin_players'))
    db.session.delete(player)
    db.session.commit()
    flash(f'Player {player.username} has been removed.', 'success')
    return redirect(url_for('admin_players'))


# ---------------------------------------------------------------------------
# Admin Tournaments
# ---------------------------------------------------------------------------

@app.route('/admin/tournaments')
@login_required
@admin_required
def admin_tournaments():
    all_t = Tournament.query.order_by(Tournament.created_at.desc()).all()
    return render_template('admin/tournaments.html', tournaments=all_t)


@app.route('/admin/tournaments/create', methods=['GET', 'POST'])
@login_required
@admin_required
def admin_create_tournament():
    if request.method == 'POST':
        name        = request.form.get('name', '').strip()
        game        = request.form.get('game', '').strip()
        description = request.form.get('description', '').strip()
        prize_pool  = request.form.get('prize_pool', '$0').strip()
        max_players = int(request.form.get('max_players', 32) or 32)
        status      = request.form.get('status', 'upcoming')
        sd          = request.form.get('start_date', '')
        start_date  = datetime.strptime(sd, '%Y-%m-%d') if sd else None

        t = Tournament(name=name, game=game, description=description,
                       prize_pool=prize_pool, max_players=max_players,
                       status=status, start_date=start_date)
        db.session.add(t)
        db.session.commit()
        flash(f'Tournament "{name}" created!', 'success')
        return redirect(url_for('admin_tournaments'))

    return render_template('admin/create_tournament.html')


@app.route('/admin/tournaments/edit/<int:t_id>', methods=['GET', 'POST'])
@login_required
@admin_required
def admin_edit_tournament(t_id):
    t = db.session.get(Tournament, t_id) or abort(404)
    if request.method == 'POST':
        t.name        = request.form.get('name', t.name).strip()
        t.game        = request.form.get('game', t.game).strip()
        t.description = request.form.get('description', '').strip()
        t.prize_pool  = request.form.get('prize_pool', t.prize_pool).strip()
        t.max_players = int(request.form.get('max_players', t.max_players) or t.max_players)
        t.status      = request.form.get('status', t.status)
        sd = request.form.get('start_date', '')
        if sd:
            t.start_date = datetime.strptime(sd, '%Y-%m-%d')
        db.session.commit()
        flash('Tournament updated!', 'success')
        return redirect(url_for('admin_tournaments'))

    return render_template('admin/edit_tournament.html', tournament=t)


@app.route('/admin/tournaments/delete/<int:t_id>', methods=['POST'])
@login_required
@admin_required
def admin_delete_tournament(t_id):
    t = db.session.get(Tournament, t_id) or abort(404)
    db.session.delete(t)
    db.session.commit()
    flash('Tournament deleted.', 'success')
    return redirect(url_for('admin_tournaments'))


@app.route('/admin/tournaments/view/<int:t_id>')
@login_required
@admin_required
def admin_view_tournament(t_id):
    t = db.session.get(Tournament, t_id) or abort(404)
    all_players = User.query.filter_by(role='player').all()
    matches = t.matches.order_by(Match.played_at.desc()).all()
    return render_template('admin/view_tournament.html',
                           tournament=t, all_players=all_players, matches=matches)


# ---------------------------------------------------------------------------
# Admin Matches
# ---------------------------------------------------------------------------

@app.route('/admin/matches/create', methods=['POST'])
@login_required
@admin_required
def admin_create_match():
    t_id       = int(request.form.get('tournament_id', 0))
    p1_id      = int(request.form.get('player1_id', 0))
    p2_id      = int(request.form.get('player2_id', 0))
    winner_id  = int(request.form.get('winner_id', 0) or 0)
    score_p1   = int(request.form.get('score_p1', 0) or 0)
    score_p2   = int(request.form.get('score_p2', 0) or 0)
    round_name = request.form.get('round_name', 'Group Stage').strip()

    if p1_id == p2_id:
        flash('Player 1 and Player 2 must be different.', 'danger')
        return redirect(url_for('admin_view_tournament', t_id=t_id))

    p1 = db.session.get(User, p1_id)
    p2 = db.session.get(User, p2_id)
    if not p1 or not p2:
        flash('Invalid players selected.', 'danger')
        return redirect(url_for('admin_view_tournament', t_id=t_id))

    match = Match(tournament_id=t_id, player1_id=p1_id, player2_id=p2_id,
                  winner_id=winner_id if winner_id else None,
                  score_p1=score_p1, score_p2=score_p2, round_name=round_name)
    db.session.add(match)

    # Update W/L stats
    if winner_id:
        winner = db.session.get(User, winner_id)
        loser  = p2 if winner_id == p1_id else p1
        if winner:
            winner.wins   = (winner.wins   or 0) + 1
        if loser:
            loser.losses  = (loser.losses  or 0) + 1

    db.session.commit()
    flash('Match recorded and stats updated!', 'success')
    return redirect(url_for('admin_view_tournament', t_id=t_id))


# ---------------------------------------------------------------------------
# Player Dashboard
# ---------------------------------------------------------------------------

@app.route('/player/dashboard')
@login_required
@player_required
def player_dashboard():
    matches        = current_user.get_matches(10)
    my_tournaments = current_user.tournaments_reg
    return render_template('player/dashboard.html',
                           matches=matches,
                           my_tournaments=my_tournaments)


@app.route('/player/profile/edit', methods=['GET', 'POST'])
@login_required
@player_required
def player_edit_profile():
    RANKS = ['Unranked', 'Bronze', 'Silver', 'Gold', 'Platinum', 'Diamond', 'Master', 'Grandmaster']
    if request.method == 'POST':
        current_user.game_tag   = request.form.get('game_tag', '').strip() or current_user.game_tag
        current_user.rank       = request.form.get('rank', current_user.rank)
        current_user.team       = request.form.get('team', '').strip()
        current_user.bio        = request.form.get('bio', '').strip()
        current_user.wins       = int(request.form.get('wins', 0) or 0)
        current_user.losses     = int(request.form.get('losses', 0) or 0)
        current_user.avatar_url = request.form.get('avatar_url', '').strip() or current_user.avatar_url

        new_pass = request.form.get('new_password', '')
        if new_pass:
            if new_pass == request.form.get('confirm_new_password', ''):
                current_user.set_password(new_pass)
            else:
                flash('New passwords do not match.', 'danger')
                return render_template('player/edit_profile.html', ranks=RANKS)

        db.session.commit()
        flash('Profile updated successfully!', 'success')
        return redirect(url_for('player_dashboard'))

    return render_template('player/edit_profile.html', ranks=RANKS)


@app.route('/player/leaderboard')
@login_required
@player_required
def player_leaderboard():
    players = User.query.filter_by(role='player').order_by(User.wins.desc(), User.losses.asc()).all()
    return render_template('player/leaderboard.html', players=players)


@app.route('/player/tournaments')
@login_required
@player_required
def player_tournaments():
    all_t  = Tournament.query.order_by(Tournament.start_date.asc()).all()
    my_ids = {t.id for t in current_user.tournaments_reg}
    return render_template('player/tournaments.html', tournaments=all_t, my_ids=my_ids)


@app.route('/player/tournaments/register/<int:t_id>', methods=['POST'])
@login_required
@player_required
def player_register_tournament(t_id):
    t = db.session.get(Tournament, t_id) or abort(404)
    if t.status == 'completed':
        flash('This tournament is already completed.', 'danger')
    elif current_user in t.registered_players:
        flash('You are already registered for this tournament.', 'info')
    elif t.spots_left <= 0:
        flash('No spots left in this tournament.', 'danger')
    else:
        t.registered_players.append(current_user)
        db.session.commit()
        flash(f'You have registered for {t.name}!', 'success')
    return redirect(url_for('player_tournaments'))


# ---------------------------------------------------------------------------
# Error handlers
# ---------------------------------------------------------------------------

@app.errorhandler(404)
def not_found(e):
    return render_template('errors/404.html'), 404

@app.errorhandler(403)
def forbidden(e):
    return render_template('errors/403.html'), 403

@app.errorhandler(500)
def server_error(e):
    return render_template('errors/500.html'), 500


# ---------------------------------------------------------------------------
# Seeder — demo data for judges demo
# ---------------------------------------------------------------------------

def seed_demo_data():
    """Populate 10 demo players, 3 tournaments, and demo matches."""
    TAGS  = ['NxShadow', 'BladeXX', 'SilentK', 'PhntmAce', 'StrikViper',
             'LunarGG', 'ToxicWave', 'ZeroGlitch', 'NebulaX', 'CyberRift']
    TEAMS = ['Team Nexus', 'Shadow Wolves', 'Neon Falcons', 'Iron Surge', 'Void Raiders']

    demo_players = [
        ('nexus_shadow', 'nexus@xcore.gg',   'Grandmaster', TEAMS[0], 142, 28),
        ('blade_xx',     'blade@xcore.gg',    'Master',      TEAMS[1],  98, 34),
        ('silent_k',     'silentk@xcore.gg',  'Diamond',     TEAMS[2],  87, 41),
        ('phantom_ace',  'phantom@xcore.gg',  'Diamond',     TEAMS[3],  76, 39),
        ('strik_viper',  'strik@xcore.gg',    'Platinum',    TEAMS[4],  65, 50),
        ('lunar_gg',     'lunar@xcore.gg',    'Platinum',    TEAMS[0],  54, 48),
        ('toxic_wave',   'toxic@xcore.gg',    'Gold',        TEAMS[1],  45, 60),
        ('zero_glitch',  'zero@xcore.gg',     'Gold',        TEAMS[2],  38, 55),
        ('nebula_x',     'nebula@xcore.gg',   'Silver',      TEAMS[3],  29, 61),
        ('cyber_rift',   'cyber@xcore.gg',    'Bronze',      TEAMS[4],  15, 70),
    ]

    players = []
    for i, (uname, email, rank, team, wins, losses) in enumerate(demo_players):
        existing = User.query.filter_by(username=uname).first()
        if existing:
            players.append(existing)
            continue
        p = User(username=uname, email=email, role='player',
                 game_tag=TAGS[i], rank=rank, team=team,
                 wins=wins, losses=losses,
                 bio=f'{rank}-tier competitor representing {team}. Passionate about esports and competitive gaming.')
        p.set_password('Player@1234')
        db.session.add(p)
        players.append(p)

    db.session.flush()

    # Tournaments
    t1 = Tournament.query.filter_by(name='X-CORE WORLD CHAMPIONSHIP 2026').first()
    if not t1:
        t1 = Tournament(name='X-CORE WORLD CHAMPIONSHIP 2026', game='Valorant',
                        prize_pool='$10,000', status='ongoing', max_players=16,
                        description='Flagship annual championship of the X-CORE circuit. Top 16 players battle for the grand prize.',
                        start_date=datetime(2026, 3, 15))
        db.session.add(t1)

    t2 = Tournament.query.filter_by(name='NEON CUP — Season 4').first()
    if not t2:
        t2 = Tournament(name='NEON CUP — Season 4', game='CS2',
                        prize_pool='$5,000', status='upcoming', max_players=32,
                        description='High-stakes CS2 invitational with top-ranked players from across the region.',
                        start_date=datetime(2026, 4, 5))
        db.session.add(t2)

    t3 = Tournament.query.filter_by(name='IRON CLASH INVITATIONAL').first()
    if not t3:
        t3 = Tournament(name='IRON CLASH INVITATIONAL', game='League of Legends',
                        prize_pool='$2,500', status='completed', max_players=8,
                        description='Closed-bracket team invitational — concluded season 1.',
                        start_date=datetime(2026, 2, 1))
        db.session.add(t3)

    db.session.flush()

    # Register players to tournaments
    if players and t1 and not t1.registered_players:
        for p in players[:8]:
            t1.registered_players.append(p)
    if players and t2 and not t2.registered_players:
        for p in players[:6]:
            t2.registered_players.append(p)
    if players and t3 and not t3.registered_players:
        for p in players[:4]:
            t3.registered_players.append(p)

    db.session.flush()

    # Demo matches
    if Match.query.count() == 0 and len(players) >= 4:
        match_data = [
            (t1, players[0], players[1], players[0], 13, 7,  'Quarter Final'),
            (t1, players[2], players[3], players[2], 13, 9,  'Quarter Final'),
            (t1, players[4], players[5], players[5], 8,  13, 'Group Stage'),
            (t3, players[0], players[2], players[0], 2,  0,  'Grand Final'),
            (t3, players[1], players[3], players[1], 2,  1,  'Semi Final'),
        ]
        for t, p1, p2, win, sp1, sp2, rnd in match_data:
            m = Match(tournament_id=t.id, player1_id=p1.id, player2_id=p2.id,
                      winner_id=win.id, score_p1=sp1, score_p2=sp2,
                      round_name=rnd, played_at=datetime(2026, 3, 16, 14, 0))
            db.session.add(m)

    db.session.commit()
    print('[X-CORE] Demo data seeded successfully.')


# ---------------------------------------------------------------------------
# App initializer
# ---------------------------------------------------------------------------

def create_tables():
    with app.app_context():
        db.create_all()
        if not User.query.filter_by(role='admin').first():
            admin = User(username='xcore_admin', email='admin@xcore.gg', role='admin')
            admin.set_password('Admin@1234')
            db.session.add(admin)
            db.session.commit()
            print('[X-CORE] Default admin created: xcore_admin / Admin@1234')
        seed_demo_data()


if __name__ == '__main__':
    create_tables()
    app.run(debug=True, port=5000)
