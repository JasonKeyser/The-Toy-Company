import django_filters
from django.db.models import Count, Q, Max, F, FloatField
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.models import User
from .models import Post, Toy, Player, Turn, ToyProductionOutcome, Difficulty, Game, AdvertisingProfile, \
    AdvertisingCampaign, InsuranceEvent, InsuranceEventOutcome,Equipment, PlayerLoan, InterestRateProfile, Toy_Basket, ChallengeRun
from .services.game_engine import GameEngine, mark_player_lost, check_challenge_timeout
from .services.distributions import calculate_product_chances, toy_settings
from django.views.generic import (
    ListView,
    DetailView,
    CreateView,
    UpdateView,
    DeleteView)
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.urls import reverse
from users.guest import is_guest_user, create_guest_user

class PostListView(ListView):
    model = Post

from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from .forms import UnitsManufacturedForm, BaseUnitsFormSet, FactoryExpansionForm, AdvertisementCampaignForm, \
    InsuranceCoverageTakenForm, BaseCoverageFormSet, EquipmentForm, LoanForm, AdditionalPrincipalForm, RnDSpendForm, TimeframeForm, \
    TopPlayersFilterForm
from django.forms import formset_factory
import json
from .icons import get_toy_color, get_toy_icon
from .filters import PlayerFilter, LeaderboardFilter, TopPlayerFilter
from datetime import datetime, timezone, timedelta
from django.db.models.functions import Round, Cast
import random

class PostListView(ListView):
    model = Post
    template_name = 'game/home.html'
    context_object_name = 'posts'
    ordering = ['-date_posted']
    paginate_by = 5


class UserPostListView(ListView):
    model = Post
    template_name = 'game/user_posts.html'
    context_object_name = 'posts'
    paginate_by = 5

    def get_queryset(self):
        user = get_object_or_404(User, username=self.kwargs.get('username'))
        return Post.objects.filter(author=user).order_by('-date_posted')



class PostDetailView(DetailView):
    model = Post

class PostCreateView(LoginRequiredMixin, CreateView):
    model = Post
    fields = ['title', 'content']

    def form_valid(self, form):
        form.instance.author = self.request.user
        return super().form_valid(form)

class PostUpdateView(LoginRequiredMixin, UserPassesTestMixin, UpdateView):
    model = Post
    fields = ['title', 'content']

    def form_valid(self, form):
        form.instance.author = self.request.user
        return super().form_valid(form)

    def test_func(self):
        post = self.get_object()
        if self.request.user == post.author:
            return True
        return False


class PostDeleteView(LoginRequiredMixin, UserPassesTestMixin, DeleteView):
    model = Post
    success_url = '/'

    def test_func(self):
        post = self.get_object()
        if self.request.user == post.author:
            return True
        return False



def about(request):
    context = {
        'title' : "About",
    }
    return render(request, 'game/about.html', context)

def get_active_player(user):

        return (Player.objects
            .filter(user=user, status="still_playing")
            .order_by("-id")
            .first())

def get_current_game(user):
    """This player's most recent game (in progress or just finished), or None.
    Never use Game.objects.last(): that is the newest game on the whole site, i.e. someone else's."""
    return Game.objects.filter(player__user=user).order_by("-id").first()

def _start_new_playthrough(user, difficulty_obj, company_name, mode, challenge_run=None):
    player = Player.objects.create(
        user=user,
        difficulty=difficulty_obj,
        name=user.username,
        cash=difficulty_obj.starting_cash,
        total_equity=difficulty_obj.starting_cash,
        factory_space=difficulty_obj.starting_factory_space,
        company_name=company_name,
        mode=mode,
        challenge_run=challenge_run,
    )


    possibilities = ["A", "B", "C", "D"]
    if str(difficulty_obj) == 'Hard':
        game_choice = possibilities[ random.randint(0,3) ]


    else:
        game_choice = "A"


    toy_basket = Toy_Basket.objects.create()
    for toy in toy_settings[game_choice]:
        Toy.objects.create(
            name=toy["name"],
            price_per_unit=toy["Price"],
            cost_per_unit=toy["Cost"],
            demand_distribution_json=toy['distribution'],
            toy_basket=toy_basket,
            enabled=toy["default"],
            default_toy=toy["default"],
        )

    Game.objects.create(player=player, toy_basket=toy_basket)
    return player


def game_begin(request):
    user = request.user
    is_guest = is_guest_user(user)
    signup_url = f"{reverse('register')}?next={reverse('game-begin')}"

    if request.method == "POST":
        mode = request.POST.get("mode", "freeplay")
        company_name = request.POST.get("factory_name")

        # Challenge Mode is on the global leaderboard, so it needs a real account
        if mode == "challenge" and (not user.is_authenticated or is_guest):
            if is_guest:
                messages.info(request, "Create a free account to play Challenge Mode. Your guest games will be kept.")
            else:
                messages.info(request, "Create a free account (or log in) to play Challenge Mode.")
            return redirect(signup_url)

        # Freeplay without an account: the page's pop-up sends play_as_guest=1
        if not user.is_authenticated:
            if request.POST.get("play_as_guest") != "1":
                return redirect(signup_url)
            user = create_guest_user(request)

        if mode == "challenge":
            difficulty_obj = Difficulty.objects.get(name="hard")
            challenge_run = ChallengeRun.objects.create(
                user=user,
                difficulty=difficulty_obj,
                company_name=company_name
            )
        else:
            difficulty_value = request.POST.get("difficulty")
            difficulty_obj = Difficulty.objects.get(name=difficulty_value)
            challenge_run = None

        _start_new_playthrough(user, difficulty_obj, company_name, mode, challenge_run)

        return redirect("game-production")

    return render(request, "game/game_begin.html", {'is_guest': is_guest})


@login_required
def challenge_continue(request, run_id):
    run = get_object_or_404(ChallengeRun, id=run_id, user=request.user)

    if run.status != "in_progress" or run.lives_remaining <= 0:
        return redirect("game-begin")

    _start_new_playthrough(run.user, run.difficulty, run.company_name, "challenge", run)

    return redirect("game-production")





CREDIT_RATING_TIERS = {
    0: ("B", 75),
    1: ("BB", 100),
    2: ("BBB", 125),
    3: ("A", 150),
    4: ("AA", 175),
    5: ("AAA", 200),
}

@login_required
def game(request):
    player = get_active_player(request.user)
    if player is None:
        return redirect("game-begin")
    game = Game.objects.filter(player=player).first()



    if check_challenge_timeout(player):
        return render(request, "game/game_over.html", {"player": player, "run": player.challenge_run})

    toy_basket = Toy_Basket.objects.filter(game=game).first()

    all_enabled = True
    for toy in toy_basket.toys.all():
        if not toy.enabled:
            all_enabled = False

    toys = toy_basket.toys.filter(enabled=True)

    UnitsFormSet = formset_factory(
        UnitsManufacturedForm,
        formset=BaseUnitsFormSet,
        extra = len(toys)
        )

    insurance_events = InsuranceEvent.objects.all()
    CoverageFormSet = formset_factory(
        InsuranceCoverageTakenForm,
        formset=BaseCoverageFormSet,
        extra = len(insurance_events),
        )

    current_turn = player.turn_number
    active_campaigns = player.campaigns.all()
    current_boost = sum(c.boost_for_turn(current_turn) for c in active_campaigns)

    # upcoming boosts for the next N turns (for the widget)
    upcoming_boosts = []
    for offset in range(1, 4):
        future_turn = current_turn + offset
        boost = sum(c.boost_for_turn(future_turn) for c in active_campaigns)
        upcoming_boosts.append((future_turn, round(boost * 100)))

    # available ad profiles for this difficulty
    available_ad_profiles = AdvertisingProfile.objects.filter(difficulty=player.difficulty)


    equipment = Equipment.objects.all()
    success_notifications = []
    error_notifications = []


    min_years_of_financial_history = player.difficulty.min_years_of_financial_history
    min_yrs_met = player.turn_number > min_years_of_financial_history

    recent_turns = Turn.objects.filter(player=player).order_by("-turn_number")[:5]
    credit_score = sum(1 for t in recent_turns if t.EBITDA >= 0)
    credit_rating, credit_rating_max_credit = CREDIT_RATING_TIERS[credit_score]

    active_loans = player.loans.filter(is_paid_off=False)
    if active_loans.count() > 0:
        current_loan_outstanding = True
    else:
        current_loan_outstanding = False

    eligible = (min_yrs_met == True) and (current_loan_outstanding == False)

    if eligible:
        max_credit = credit_rating_max_credit
    else:
        max_credit = "N/A"

    rolled_rate = player.next_offered_rate
    loan_offer = {
        "interest_rate": rolled_rate,
        "loan_length": 10,
        "credit_score": credit_score,
        "credit_rating": credit_rating,
        "max_credit": max_credit,
        "eligible": eligible,
        "min_yrs_met": min_yrs_met,
        "current_loan_outstanding": current_loan_outstanding,
    }



    # Edge case: the player cannot afford rent even with zero production/capex/ads/
    # insurance and the maximum possible loan, so no submittable form exists. Treat
    # this as bankruptcy now instead of leaving them stuck on an unsubmittable page.
    max_possible_borrowing = max_credit if (eligible and current_loan_outstanding == False) else 0
    if player.cash + max_possible_borrowing < player.difficulty.rent_cost:
        mark_player_lost(player, "went bankrupt")
        return render(request, "game/game_over.html", {"player": player, "run": player.challenge_run})

    # y = mx + b
    factory_space_cost = (player.difficulty.factory_space_cost_coefficient * player.factory_space) + 5


    TUTORIAL_STEPS = [
        {'element': '#stat-pills', 'popover': {'title': 'Player Stats',
                                               'description': 'Keep track of your progress here; You start with some cash and a small factory (each space = 1 toy).'}},
        {'element': '#toy-table', 'popover': {'title': 'Production Planning',
                                              'description': 'Decide how many toys of each type you will produce this turn. You will be limited by your factory space and your cash.'}},
        {'element': '#demand-distros', 'popover': {'title': 'Demand Distributions',
                                                   'description': "After you submit, dice will roll to determine how many of each toy is sold according to their demand distributions. Styles in children's toys move quickly, as a result - no inventory is kept for unsold toys."}},
        {'element': '#investment-header', 'popover': {'title': 'Investments',
                                                      'description': 'You can also invest money back into your business: expand factory space, purchase equipment, advertise, or research & development.'}},
    ]

    if player.difficulty.insurance_enabled:
        TUTORIAL_STEPS.append({'element': '#Insurance-header', 'popover': {'title': 'Insurance',
                                                     'description': 'Insure your business against potential disasters which may befall you - also determined by a dice roll each turn.'}})

    if player.difficulty.financing_enabled:
        TUTORIAL_STEPS.append(        {'element': '#financing-header',
         'popover': {'title': 'Financing', 'description': 'Take on a loan to help with investment/cash flow needs.'}})


    TUTORIAL_STEPS.append({'popover': {'title': 'Good Luck', 'description': 'Make the most of your resources.'}})

    if player.user.profile.has_seen_tutorial:
        show_tutorial = False
    else:
        show_tutorial = True
        player.user.profile.has_seen_tutorial = True
        player.user.profile.save()



    if request.method == "POST":
        toyformset = UnitsFormSet(request.POST, factory_space=player.factory_space, prefix="toys")
        coverageformset = CoverageFormSet(request.POST, prefix="coverage")
        inv_expansion_form = FactoryExpansionForm(request.POST)
        rnd_form = RnDSpendForm(request.POST)
        loan_form = LoanForm(request.POST)
        additional_principal_form = AdditionalPrincipalForm(request.POST)
        ad_form = AdvertisementCampaignForm(request.POST, difficulty=player.difficulty)
        equipment_form = EquipmentForm(request.POST, equipment_bought=player.equipment_bought)

        if toyformset.is_valid() and inv_expansion_form.is_valid() and ad_form.is_valid() and coverageformset.is_valid() and equipment_form.is_valid()\
                and loan_form.is_valid() and rnd_form.is_valid() and additional_principal_form.is_valid():

            difficulty = player.difficulty

            if difficulty.ads_enabled:
                selected_ad_profile = ad_form.cleaned_data.get("ad_campaign")
                ad_cost = selected_ad_profile.cost if selected_ad_profile else 0
            else:
                selected_ad_profile = None
                ad_cost = 0

            if difficulty.equipment_enabled:
                selected_equipment = equipment_form.cleaned_data.get("equipment")
            else:
                selected_equipment = None

            if selected_equipment:
                equipment_cost = selected_equipment.cost
                player.equipment_bought = True
                player.equipment_name = selected_equipment.name
                cost_savings_coefficient = selected_equipment.cost_savings_percent
                player.depreciation_expense_ends_turn = player.turn_number + selected_equipment.useful_life
                player.depreciation_expense_amount = round( equipment_cost / selected_equipment.useful_life, 2)
            else:
                equipment_cost = 0
                cost_savings_coefficient = player.cost_savings_coefficient



            toy_production_choices = {}
            toy_cost = 0

            for tform, toy in zip(toyformset, toys):
                units = tform.cleaned_data.get("units_to_manufacture", 0)
                toy_cost += toy.adjusted_cost(player.cost_savings_coefficient) * units
                toy_production_choices[toy] = units


            insurance_coverage_choices = {}
            premium_cost = 0

            if difficulty.insurance_enabled:
                for iform, insurance_event in zip(coverageformset, insurance_events):
                    coverage_taken = iform.cleaned_data.get("coverage_taken", 0)
                    if coverage_taken:
                        premium_cost += insurance_event.premium_cost
                    insurance_coverage_choices[insurance_event] = coverage_taken

            extra_space = inv_expansion_form.cleaned_data.get("extra_space", 0)

            expansion_cost = extra_space * factory_space_cost

            if difficulty.rnd_enabled:
                rnd_spend = rnd_form.cleaned_data.get("rnd_spend", 0)
                player.cumulative_rnd_spend += rnd_spend
            else:
                rnd_spend = 0



            if difficulty.financing_enabled:
                borrowed_amount = loan_form.cleaned_data.get("borrowed_amount", 0)
                additional_principal_paid = additional_principal_form.cleaned_data.get("additional_principal", 0)
            else:
                borrowed_amount = 0
                additional_principal_paid = 0

            if borrowed_amount > 0 and loan_offer["eligible"] and borrowed_amount > loan_offer["max_credit"]:
                error_notifications.append(
                    f"Borrowed amount ${borrowed_amount} exceeds your maximum credit available of ${round(loan_offer['max_credit'], 0)}."
                )
                # fall through to return render() at the bottom
            else:
                # ... proceed with existing spend check and game engine logic


                rent = player.difficulty.rent_cost
                cogs = toy_cost
                opex = rent + ad_cost + premium_cost + rnd_spend
                capex = expansion_cost + equipment_cost


                total_proposed_spend = cogs + opex + capex
                if total_proposed_spend > (player.cash + borrowed_amount):
                    toyformset._non_form_errors = toyformset.error_class([
                        f"Insufficent Funds! Total planned expenditure is ${round(total_proposed_spend, 0)}, but you only have ${round(player.cash + borrowed_amount,0)}."
                    ])
                else:

                    player.factory_space += extra_space
                    player.save()


                    if borrowed_amount > 0:
                        loan = PlayerLoan(
                            player=player,
                            taken_on_turn=player.turn_number,
                            annual_interest_rate= loan_offer["interest_rate"],
                            loan_length= loan_offer["loan_length"],
                            principal= borrowed_amount,
                            outstanding_balance= borrowed_amount,
                        )
                        loan.annual_payment = loan.compute_annual_payment()
                        loan.save()


                    if selected_ad_profile and difficulty.ads_enabled:
                        AdvertisingCampaign.objects.create(
                            player=player,
                            profile=selected_ad_profile,
                            purchased_on_turn=player.turn_number
                        )

                    capex_choices = {
                        'expansion_cost': expansion_cost,
                        'equipment_cost': equipment_cost,
                    }

                    engine = GameEngine()
                    turn = engine.process_turn(player, toy_production_choices, toy_basket, insurance_coverage_choices, ad_cost, rnd_spend, capex_choices, cost_savings_coefficient, borrowed_amount, additional_principal_paid, show_tutorial)
                    return render(request, "game/dice_roll.html", {"turn": turn})

    elif request.method == "GET":
        #Alerts for new items
        last_turn = Turn.objects.filter(player=player).order_by("-turn_number").first()


        if last_turn and last_turn.expansion_cost > 0:
            success_notifications.append(f"🏭 Factory Space increased to {player.factory_space}!")

        if last_turn and last_turn.equipment_cost > 0:
            savings_pct = round((1 - float(player.cost_savings_coefficient)) * 100)
            success_notifications.append(
                f"⚙️ {player.equipment_name} now installed! "
                f"Cost per unit on all toys is reduced by {savings_pct}%."
            )
        if last_turn and last_turn.new_product_produced:
            toy_icon = get_toy_icon(player.unlocked_toy_name)
            success_notifications.append(f"New Toy Unlocked {toy_icon}{player.unlocked_toy_name}!")
        two_turns_ago = Turn.objects.filter(player=player, turn_number=current_turn - 2).first()
        first_eligible_turn = (player.turn_number == min_years_of_financial_history + 1) and player.difficulty.financing_enabled
        if two_turns_ago:
            just_paid_off_loan = player.difficulty.financing_enabled and eligible and two_turns_ago.loans_payable > 0
        else:
            just_paid_off_loan = False

        if first_eligible_turn or just_paid_off_loan:
            success_notifications.append(
                f"💵 {player.company_name} is now eligible for debt financing! "
            )

        toyformset = UnitsFormSet(factory_space=player.factory_space, prefix="toys")

        prior_coverage = {}
        if last_turn:
            prior_coverage = {
                d.insurance_event_id: d.coverage_active
                for d in last_turn.insurance_decisions.all()
            }

        coverageformset = CoverageFormSet(
            prefix="coverage",
            initial=[
                {"coverage_taken": "insure" if prior_coverage.get(event.pk) else "assume_risk"}
                for event in insurance_events
            ],
        )


    # happens no matter what
    last_turn = Turn.objects.filter(player=player).order_by("-turn_number").first()
    form_and_events = [
        (form, event)
        for form, event in zip(coverageformset, insurance_events)
    ]
    inv_expansion_form = FactoryExpansionForm()
    rnd_form = RnDSpendForm()
    loan_form = LoanForm()
    additional_principal_form = AdditionalPrincipalForm()
    ad_form = AdvertisementCampaignForm(difficulty=player.difficulty)
    equipment_form = EquipmentForm(equipment_bought=player.equipment_bought)


    outstanding_loan_details = {}
    if last_turn and current_loan_outstanding:
        outstanding_loan = player.loans.filter(is_paid_off=False).order_by("-taken_on_turn").first()

        years_elapsed = player.turn_number - outstanding_loan.taken_on_turn

        outstanding_loan_details = {
            "interest_due": outstanding_loan.interest_due(),
            "principal_due": outstanding_loan.principal_due(),
            "total_payment_due": outstanding_loan.compute_annual_payment(),
            "years_remaining": outstanding_loan.loan_length - years_elapsed,
        }
    else:
        outstanding_loan = 0


    form_and_toys = [
        (form, toy, toy.adjusted_cost(player.cost_savings_coefficient))
        for form, toy in zip(toyformset, toys)
    ]

    default_locked_toys = toy_basket.toys.filter(default_toy=False).all()
    rnd_odds_json = {
        "success_cost_coefficient": float(player.difficulty.new_product_success_cost_coefficient or 0),
        "success_b": float(player.difficulty.new_product_success_b or 0),
        "slope_racecar": float(player.difficulty.slope_racecar or 0),
        "intercept_racecar": float(player.difficulty.intercept_racecar or 0),
        "slope_doll": float(player.difficulty.slope_doll or 0),
        "peak_doll": float(player.difficulty.peak_doll or 0),
        "intercept_doll": float(player.difficulty.intercept_doll or 0),
        "locked_toys": [
            {
                "name": t.name,
                "enabled": t.enabled,
                "icon": get_toy_icon(t.name),
                "color": get_toy_color(t.name),
            }
            for t in default_locked_toys
        ],
    }


    ad_profiles_json = {
        str(p.id): {
            "cost": float(p.cost),
            "boost_schedule": p.boost_schedule,
            "name": p.name,
        }
        for p in available_ad_profiles
    }

    equipment_json = {
        str(e.id): {
            "cost": float(e.cost),
            "cost_savings_percent": float(e.cost_savings_percent),
            "name": e.name,
        }
        for e in equipment
    }

    return render(request, "game/production.html", {
            "player": player,
            "factory_space_cost": factory_space_cost,
            "current_boost":current_boost,
            "toyformset": toyformset,
            "form_and_toys": form_and_toys,
            "all_enabled" : all_enabled,
            "form_and_events": form_and_events,
            "coverageformset": coverageformset,
            "insurance_events": insurance_events,
            "inv_expansion_form": inv_expansion_form,
            "rnd_form": rnd_form,
            "loan_offer": loan_offer,
            "loan_form": loan_form,
            "outstanding_loan": outstanding_loan,
            "outstanding_loan_details": outstanding_loan_details,
            "additional_principal_form": additional_principal_form,
            "ad_form": ad_form,
            "available_ad_profiles": available_ad_profiles,
            "current_boost": round(current_boost * 100),
            "upcoming_boosts": upcoming_boosts,
            "ad_profiles_json": ad_profiles_json,
            "rnd_odds_json": rnd_odds_json,
            "equipment_form": equipment_form,
            "equipment_json": equipment_json,
            "TUTORIAL_STEPS": TUTORIAL_STEPS,
            "show_tutorial": show_tutorial,
            'success_notifications': success_notifications,
            "error_notifications": error_notifications,
        })

@login_required
def turn_summary(request):
    game = get_current_game(request.user)
    if not game:
        return redirect("game-begin")
    player = game.player
    turn = Turn.objects.filter(player=player).order_by("-turn_number").first()
    if not turn:
        return redirect("game-production")
    production_outcomes = ToyProductionOutcome.objects.filter(turn=turn)

    # if the player won or lost - bring them to a new screen
    if player.status == "still_playing":
        return render(request, "game/turn_summary.html", {
            "turn": turn,
            "turns": [turn],
            "production_outcomes": production_outcomes,
            "show_history_link": (turn.turn_number > 1),
        })

    else:
        return render(request, "game/game_over.html", {"player": player, "run": player.challenge_run})


def game_over(request):
    user = request.user
    game = get_current_game(request.user)
    player = game.player

    if request.method == "POST":
        player.chose_to_continue = True
        player.status = "still_playing"
        player.save()
        return redirect("game-production")

    return (render(request, "game/game_over.html", {"player": player, "run": player.challenge_run} ) )


@login_required
def game_history(request):
    user = request.user
    players = Player.objects.filter(user=user).exclude(status="still_playing").order_by("-created_date")
    f = PlayerFilter(request.GET, queryset=players)

    total_games = f.qs.count()
    total_wins = f.qs.filter(game_outcome="won").count()
    win_percentage = round( total_wins / total_games, 2) if total_games else 0


    context = {"user": user,
               "filter": f,
               "total_games": total_games,
               "total_wins": total_wins,
               "win_percentage": win_percentage,}




    return render(request, "game/game_history.html", context=context)


def game_leaderboard(request):
    user = request.user
    players = Player.objects.filter(mode="challenge").exclude(status="still_playing").order_by("-created_date")
    f = LeaderboardFilter(request.GET.copy(), queryset=players, prefix="leaderboard")

    timeframe_form = TimeframeForm(request.GET or None)

    # Fallback to default initial value if form is not bound or invalid
    selected_days = '30'
    if timeframe_form.is_valid() and timeframe_form.cleaned_data.get('days'):
        selected_days = timeframe_form.cleaned_data['days']

    topplayersfilter_form = TopPlayersFilterForm(request.GET or None)
    selected_player_filter = "total_wins"
    if topplayersfilter_form.is_valid() and topplayersfilter_form.cleaned_data.get('top_player_filter'):
        selected_player_filter = topplayersfilter_form.cleaned_data['top_player_filter']

    users = User.objects.filter(is_active=True).exclude(profile__is_guest=True).annotate( total_wins = Count( 'player', filter=Q(player__game_outcome="won") & Q(player__mode="challenge") &  Q(player__created_date__gte=datetime.now(timezone.utc) - timedelta( days= int(selected_days) ) ) ) ).order_by("-total_wins")
    users = users.filter( total_wins__gt=0 )

    users = users.annotate(
        total_games = Count("player", filter=~Q(player__status="still_playing") & Q(player__mode="challenge") & Q(player__created_date__gte=datetime.now(timezone.utc) - timedelta( days= int(selected_days) ) ) )
    )

    users = users.annotate( win_percentage=
    Round(
        Cast(F("total_wins"), FloatField()) /
        Cast(F("total_games"), FloatField()), 2 )
    )

    users = users.annotate( max_equity = Max('player__total_equity') )

    users = users.order_by("-" + selected_player_filter)


    context = {"user": user,
               "game_filter": f,
               "users": users,
               'selected_days': selected_days,
               'timeframe_form': timeframe_form,
               'topplayers_form': topplayersfilter_form,
               'selected_filter': selected_player_filter,
               }

    return render(request, "game/game_leaderboard.html", context=context)


@login_required
def gross_profit_analysis(request, player):
    turns = Turn.objects.filter(player=player).order_by("turn_number")
    game = Game.objects.filter(player=player).last()
    toys = game.toy_basket.toys.filter(enabled=True)


    chart_data = {}
    toy_colors = {toy.name: get_toy_color(toy.name) for toy in toys}
    for toy in toys:
        outcomes_by_turn = {
            o.turn.turn_number: o
            for o in ToyProductionOutcome.objects.filter(turn__in=turns, toy=toy)
        }

        units_manufactured, units_sold, revenue, cogs, profit, boost, demand_percent = [], [], [], [], [], [], []
        for t in turns:
            outcome = outcomes_by_turn.get(t.turn_number)
            units_manufactured.append(outcome.units_manufactured if outcome else 0)
            units_sold.append(outcome.units_sold if outcome else 0)
            revenue.append(float(outcome.revenue) if outcome else 0)
            cogs.append(float(outcome.cogs) if outcome else 0)
            profit.append(float(outcome.profit) if outcome else 0)
            boost.append(float(outcome.demand_boost_applied) if outcome else 0)
            demand_percent.append(outcome.demand_percent if outcome else 0)

        chart_data[toy.name] = {
            "units_manufactured": units_manufactured,
            "units_sold": units_sold,
            "revenue": revenue,
            "cogs": cogs,
            "profit": profit,
            "boost": boost,
            "demand_percent": demand_percent
        }

    context = {
        "turn": turns.last(),
        "turn_numbers_json": json.dumps([t.turn_number for t in turns]),
        "chart_data_json": json.dumps(chart_data),
        "toy_colors_json": json.dumps(toy_colors),
    }
    return render(request, "game/gross_profit_analysis.html", context)




@login_required
def financial_history(request, player):
    turns = Turn.objects.filter(player=player)
    turn = turns.order_by("-turn_number").first()
    production_outcomes = ToyProductionOutcome.objects.filter(turn=turn)
    insurance_events = InsuranceEvent.objects.all()

    return render(request, "game/financial_history.html", {
        "turns": turns,
        "turn": turn,
        "production_outcomes": production_outcomes,
        "insurance_events": insurance_events,
    })

@login_required
def financial_summary_card(request):
    game = get_current_game(request.user)
    if not game:
        return redirect("game-begin")

    player = game.player
    turns = Turn.objects.filter(player=player)

    return render(request, "game/financial_summary_card.html", {
        "turns": turns,
    })

@login_required
def demand_distribution_view(request):
    game = get_current_game(request.user)
    if not game:
        return redirect("game-begin")


    player = game.player
    turns = Turn.objects.filter(player=player).order_by("turn_number")
    turn = turns.last()

    if turn:
        print(turn.turn_number)
        toy_square_filters = turn.toy_square_filters_json


    toy_basket = Toy_Basket.objects.filter(game=game).first()
    toys = toy_basket.toys.all()
    toy_distributions = []
    for toy in toys:
        # Use the toy's stored distribution
        dist = toy.demand_distribution_json
        if turn:
            blacked_squares = toy_square_filters[toy.name]

        else:
            blacked_squares = []
        # Convert to percentages for display
        # percentages = [p*100 for p in dist]

        percentages = []
        filtered = []
        for index, p in enumerate(dist):
            percentages.append(p*100)
            if index in blacked_squares:
                filtered.append(True)
            else:
                filtered.append(False)

        filters_and_percentages = zip(filtered, percentages)



        toy_distributions.append({
            "toy": toy,
            "filters_and_percentages": filters_and_percentages,
        })

    percentage_range = range(1, len(dist) + 1)
    context = {
        "toy_distributions": toy_distributions,
        "percentage_range": percentage_range,
    }

    return render(request, "game/demand_distribution.html", context)



@login_required
def insurance_distribution_view(request):
    insurance_events = InsuranceEvent.objects.all()
    insurance_distributions = []
    for insurance_event in insurance_events:
        dist = insurance_event.demand_distribution_json
        # Convert to percentages for display
        disaster_costs = [c for c in dist]
        insurance_distributions.append({
            "insurance_event": insurance_event,
            "disaster_costs": disaster_costs
        })

    cost_range = range(1, len(dist) + 1)
    context = {
        "insurance_distributions": insurance_distributions,
        "cost_range": cost_range,
    }

    return render(request, "game/insurance_distribution.html", context)



@login_required
def interest_rate_distribution_view(request):
    game = get_current_game(request.user)
    if not game:
        return redirect("game-begin")

    player = game.player
    rate_profiles = InterestRateProfile.objects.filter(difficulty=player.difficulty)

    credit_rating_tiers = [
        {"years_positive": score, "rating": rating, "max_credit": amount}
        for score, (rating, amount) in CREDIT_RATING_TIERS.items()
    ]

    context = {
        "rate_profiles": rate_profiles,
        'credit_rating_tiers': credit_rating_tiers,
    }
    return render(request, "game/interest_rate_distribution.html", context)


@login_required
def rnd_new_product_success_distribution_view(request):
    game = get_current_game(request.user)
    if not game:
        return redirect("game-begin")

    player = game.player
    m = player.difficulty.new_product_success_cost_coefficient
    b = player.difficulty.new_product_success_b
    toy_basket = Toy_Basket.objects.filter(game=game).first()
    toys = toy_basket.toys.all()

    default_locked_toys = toys.filter(default_toy=False).all()

    product_probabilities = {}
    new_product_profile = {}
    for x in range(1, 251):
        if x % 25 == 0:
            y = m*x + b
            new_product_profile[str(x)] = y
            probabilities = calculate_product_chances(x, player.difficulty.slope_racecar, player.difficulty.intercept_racecar, player.difficulty.slope_doll, player.difficulty.peak_doll, player.difficulty.intercept_doll, default_locked_toys)
            product_probabilities[str(x)] = probabilities

    toy_names = []
    for toy in product_probabilities['25']:
        toy_names.append(toy)



    context = {
        "new_product_profile": new_product_profile,
        "product_probabilities": product_probabilities,
        "toy_names": toy_names,
        "toys": toys,
    }
    return render(request, "game/new_product_success_distribution.html", context)

