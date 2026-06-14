from urllib import request
from itertools import chain
from django.shortcuts import render, redirect,get_object_or_404
from django.core.paginator import Paginator,EmptyPage,PageNotAnInteger
from django.contrib import messages
from django.urls import path, reverse
from .models import *
from django.views import View
from rest_framework.views import APIView
from datetime import date,datetime as dt, timedelta
from django.db.models.functions import ExtractMonth, ExtractDay
from django.utils import timezone
from django.contrib import messages
from calendar import monthrange
from django.http import JsonResponse
from django.db import transaction, DatabaseError
from rest_framework.response import Response
import json
import os
from django.db.models import Q, Case, Count, IntegerField, Prefetch, Value, When
from django.utils.decorators import method_decorator
from . utils.decorators import *
from .notification_utils import create_notification
from collections import defaultdict
from itertools import chain
from .serializers import *


STAFF_MANAGED_MODULES = ["appointment", "photographer", "agenda", "suggestion", "complaint", "birthday"]


def camelcase(value):
    if not value:
        return ""
    return " ".join(word.capitalize() for word in value.split())


def effective_politician_for(user):
    if user.role == "politician":
        return user
    if user.role in ["politician_staff", "photographer", "media_personnel"] and user.politician_id:
        return user.politician
    return user


def can_manage_module(user, module):
    if user.role in ["admin", "politician"]:
        return True
    if user.role == "politician_staff":
        return module in (user.module_permissions or [])
    return False


def politician_team_queryset(politician):
    return User.objects.filter(Q(id=politician.id) | Q(politician=politician)).order_by("first_name", "last_name", "username")


def refresh_role_session(request, user):
    request.session['role'] = user.role
    request.session['module_permissions'] = user.module_permissions or []
    request.session['politician_id'] = user.politician_id


def notification_action_url(module, recipient):
    if recipient.role in ["admin", "politician"]:
        admin_urls = {
            "agenda": "/agenda-management/",
            "complaint": "/complaint-management/",
            "suggestion": "/suggestion-management/",
            "appointment": "/appointments/",
            "birthday": "/birthday/",
        }
        return admin_urls.get(module, "/notifications/")

    user_urls = {
        "complaint": "/my_complaints/",
        "suggestion": "/my_suggestion/",
        "appointment": "/my-appointments/",
        "birthday": "/notifications/",
    }
    return user_urls.get(module, "/notifications/")


def get_default_wishgroup():
    wishgroup, _ = Wishgroup.objects.get_or_create(name="General")
    return wishgroup


def ensure_birthday_records(users):
    default_group = get_default_wishgroup()
    records = {}
    for birthday in Birthday.objects.select_related("user", "wishgroup").filter(user__in=users):
        records[birthday.user_id] = birthday

    for user in users:
        if user.id not in records:
            records[user.id] = Birthday.objects.create(user=user, wishgroup=default_group)

    return records


def process_due_birthday_notifications():
    now = timezone.localtime()
    due_items = BirthdaySchedule.objects.select_related("birthday__user", "sender").filter(
        is_sent=False,
    )
    due_items = due_items.filter(
        Q(schedule_date__lt=now.date()) |
        Q(schedule_date=now.date(), scheduled_time__lte=now.time())
    )

    for item in due_items:
        notification = create_notification(
            recipient=item.birthday.user,
            sender=item.sender,
            module="birthday",
            title="You received a birthday wish",
            message=item.message,
            action_url="/notifications/",
            reference_type="birthday_schedule",
            reference_id=item.id,
        )
        if notification:
            item.is_sent = True
            item.save(update_fields=["is_sent"])


def resolve_birthday_message(template_id=None, message_text=""):
    template = None
    final_message = (message_text or "").strip()

    if template_id:
        template = WishTemplate.objects.filter(id=template_id).first()
        if template and not final_message:
            final_message = (template.message or "").strip()
    return template, final_message


def get_birthday_targets(birthday_ids=None, target_mode="", wishgroup_id=None):
    queryset = Birthday.objects.select_related("user", "wishgroup").filter(user__is_active=True)

    if birthday_ids:
        return queryset.filter(id__in=birthday_ids)

    if target_mode == "favorite":
        return queryset.filter(is_favorite=True)

    if target_mode == "group" and wishgroup_id:
        return queryset.filter(wishgroup_id=wishgroup_id)

    return queryset.none()


def create_birthday_wish_records(birthdays, sender, template=None, message=""):
    wishes = []
    for birthday in birthdays:
        wish = BirthdayWish.objects.create(
            birthday=birthday,
            sender=sender,
            template=template,
            message=message,
        )
        wishes.append(wish)
        try:
            create_notification(
                recipient=birthday.user,
                sender=sender,
                module="birthday",
                title="You received a birthday wish",
                message=message,
                action_url="/notifications/",
                reference_type="birthday_wish",
                reference_id=wish.id,
            )
        except DatabaseError:
            pass
    return wishes


def notify_task_submission(task, module, action_label):
    create_notification(
        recipient=task.officer_incharge,
        sender=task.user,
        module=module,
        title=f"New {action_label} submitted",
        message=f"{task.user.first_name} {task.user.last_name} submitted '{task.title}' for review.",
        action_url=notification_action_url(module, task.officer_incharge),
        reference_type="task",
        reference_id=task.id,
    )


def notify_task_update(task, module, title, message, sender=None):
    recipients = []
    if task.user_id:
        recipients.append(task.user)
    if task.officer_incharge_id and task.officer_incharge_id != task.user_id:
        recipients.append(task.officer_incharge)

    for recipient in recipients:
        create_notification(
            recipient=recipient,
            sender=sender,
            module=module,
            title=title,
            message=message,
            action_url=notification_action_url(module, recipient),
            reference_type="task",
            reference_id=task.id,
        )

class HomeViewset(View):
    get_template = "web-admin/homepage.html"

    def get(self, request, *args, **kwargs):
        try:
            user = User.objects.get(id=request.session['user_id'])
            if user.role not in ['admin', 'politician', 'politician_staff']:
                return redirect('/')
            owner = effective_politician_for(user)
            # FEED POSTS (including Polls)
            all_posts = Post.objects.prefetch_related('media_files', 'poll__options').order_by('-created_at')
            post_page = request.GET.get('page', 1)
            post_paginator = Paginator(all_posts, 5)

            try:
                posts = post_paginator.page(post_page)
            except:
                posts = []

            today = date.today()
            next_week = today + timedelta(days=7)

            current_month = today.month
            current_day = today.day

            next_month = next_week.month
            next_day = next_week.day

            birthdays_today = User.objects.filter(
                dob__day=today.day,
                dob__month=today.month
            )

            # Annotate month & day
            users_with_dob = User.objects.filter(dob__isnull=False).annotate(
                month=ExtractMonth('dob'),
                day=ExtractDay('dob')
            )

            # Handle same month vs cross-month case
            if current_month == next_month:
                upcoming_birthdays = users_with_dob.filter(
                    month=current_month,
                    day__gte=current_day,
                    day__lte=next_day
                )
            else:
                upcoming_birthdays = users_with_dob.filter(
                    (Q(month=current_month, day__gte=current_day)) |
                    (Q(month=next_month, day__lte=next_day))
                )
            # Followers / Following (Live)
            followers_count = UserFollow.objects.filter(following=owner, follower__is_active=True).count()
            following_count = UserFollow.objects.filter(follower=owner, following__is_active=True).count()

            # Calendar (Schedule & Appointments)
            schedule_count = Schedule.objects.filter(user=owner).count()
            appointment_count = Appointment.objects.filter(politician=owner).count() if owner.role == 'politician' else Appointment.objects.filter(user=user).count()
            calendar_count = schedule_count + appointment_count

            # Agenda & Development Tasks (Active ones, checking role)
            if owner.role == 'politician':
                agenda_count = Task.objects.filter(officer_incharge=owner, type='agenda', status=True).count()
                development_count = Task.objects.filter(officer_incharge=owner, type='development').count()
            else:
                agenda_count = Task.objects.filter(user=user, type='agenda', status=True).count()
                development_count = Task.objects.filter(user=user, type='development').count()
            context = {
                'user': user,
                'posts': posts,
                'polls': [],
                'upcoming_birthdays': upcoming_birthdays,
                'birthdays_today':birthdays_today,
                'followers_count': followers_count,
                'following_count': following_count,
                'calendar_count': calendar_count,
                'appointment_count': appointment_count,
                'agenda_count': agenda_count,
                'development_count': development_count,
            }

            if user:
                post_ids = [p.id for p in posts]
                reactions = PostReaction.objects.filter(user=user, post_id__in=post_ids).values_list('post_id', 'reaction')
                reaction_dict = dict(reactions)
                
                # Fetch IDs of polls the user has already voted on
                voted_poll_ids = set(PollVote.objects.filter(user=user).values_list('poll_id', flat=True))
                
                for post in posts:
                    post.user_reaction = reaction_dict.get(post.id)
                    if post.content_type == 'Poll':
                        try:
                            poll = post.poll
                            poll.user_voted = poll.id in voted_poll_ids
                        except Poll.DoesNotExist:
                            pass

            return render(request, self.get_template, context)
        except KeyError:
            return redirect('/login/')
        except Exception:
            import logging
            logging.getLogger(__name__).exception("HomeViewset failed")
            return redirect('/login/')

@method_decorator([session_required], name='dispatch')
class CreatePostView(View):
    def post(self, request, *args, **kwargs):
        try:
            user = User.objects.get(id=request.session['user_id'])
            if user.role not in ['admin', 'politician', 'politician_staff']:
                return JsonResponse({'error': 'Unauthorized'}, status=403)

            owner = effective_politician_for(user)

            title = request.POST.get('title', '').strip()
            location = request.POST.get('location', '').strip()
            post_type = request.POST.get('post_type', 'Public')
            content_type = request.POST.get('content_type', 'Text')
            content_text = request.POST.get('content_text', '').strip()
            content_files = request.FILES.getlist('content_files')
            if not content_files:
                legacy_file = request.FILES.get('content_file')
                if legacy_file:
                    content_files = [legacy_file]

            if content_files and content_type not in ['Image', 'Video']:
                content_type = 'Image'

            if content_type in ['Image', 'Video'] and content_files:
                has_image = False
                has_video = False
                for media_file in content_files:
                    ctype = media_file.content_type
                    name = media_file.name.lower() if media_file.name else ''
                    if (ctype and ctype.startswith('image/')) or name.endswith(('.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp', '.heic', '.heif')):
                        has_image = True
                    elif (ctype and ctype.startswith('video/')) or name.endswith(('.mp4', '.mov', '.avi', '.mkv', '.webm', '.flv', '.ogg')):
                        has_video = True
                if has_image:
                    content_type = 'Image'
                elif has_video:
                    content_type = 'Video'

            if not title:
                title = ""
            post = Post.objects.create(
                user=owner,
                title=title,
                location=location,
                post_type=post_type,
                content_type=content_type,
                content_text=content_text,
                content_file=None
            )
            if post.content_type in ['Image', 'Video'] and content_files:
                media_objects = []
                for media_file in content_files:
                    ctype = media_file.content_type
                    name = media_file.name.lower() if media_file.name else ''
                    mtype = 'Image'
                    if (ctype and ctype.startswith('image/')) or name.endswith(('.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp', '.heic', '.heif')):
                        mtype = 'Image'
                    elif (ctype and ctype.startswith('video/')) or name.endswith(('.mp4', '.mov', '.avi', '.mkv', '.webm', '.flv', '.ogg')):
                        mtype = 'Video'
                    else:
                        mtype = 'Image' if post.content_type == 'Image' else 'Video'
                    media_objects.append(PostMedia(post=post, file=media_file, media_type=mtype))
                PostMedia.objects.bulk_create(media_objects)

                # Safely populate content_file using the first saved PostMedia reference
                first_media = PostMedia.objects.filter(post=post).first()
                if first_media:
                    post.content_file = first_media.file
                    post.save(update_fields=['content_file'])
            if post.content_type == 'Poll':
                poll = Poll.objects.create(post=post)
                options = request.POST.getlist('poll_options[]') or request.POST.getlist('poll_options')
                for opt in options:
                    if opt.strip():
                        PollOption.objects.create(poll=poll,option_text=opt)
            return redirect(request.META.get('HTTP_REFERER', '/web-dashboard/'))
        except Exception as e:
            import traceback
            traceback.print_exc()
            return JsonResponse({'error': f'Server Error: {str(e)}'}, status=500)


@method_decorator([session_required], name='dispatch')
class DeletePostView(APIView):
    def post(self, request, *args, **kwargs):
        try:
            user = User.objects.get(id=request.session['user_id'])
            post_id = request.data.get("post_id") or request.POST.get("post_id")
            
            if not post_id:
                return JsonResponse({"status": "error", "success": False, "message": "post_id is required"}, status=400)
                
            post_obj = Post.objects.get(id=post_id)
            if post_obj.user.id == user.id or user.role == 'admin' or request.session.get('role') == 'admin':
                post_obj.delete()
                return JsonResponse({"status": "success", "success": True, "message": "Post deleted successfully"}, status=200)
            else:    
                return JsonResponse({"status": "error", "success": False, "message": "Post is not created by logged in user"}, status=403)
        except Post.DoesNotExist:
            return JsonResponse({"status": "error", "success": False, "message": "Post not found"}, status=404)
        except Exception as e:
            return JsonResponse({"status": "error", "success": False, "message": str(e)}, status=500)

@method_decorator([session_required], name='dispatch')
class ReactPostView(View):
    def post(self, request, post_id, reaction_type, *args, **kwargs):
        try:
            user = User.objects.get(id=request.session['user_id'])
            post = get_object_or_404(Post, id=post_id)

            existing = PostReaction.objects.filter(user=user, post=post).first()
            
            status = "added"
            if existing:
                if existing.reaction == reaction_type:
                    # Remove reaction (Toggle off)
                    existing.delete()
                    if reaction_type == 'sehmat':
                        post.sehmat_count = max(0, post.sehmat_count - 1)
                    else:
                        post.ashymat_count = max(0, post.ashymat_count - 1)
                    status = "removed"
                else:
                    # Change reaction type
                    old_type = existing.reaction
                    existing.reaction = reaction_type
                    existing.save()
                    
                    if reaction_type == 'sehmat':
                        post.sehmat_count += 1
                        post.ashymat_count = max(0, post.ashymat_count - 1)
                    else:
                        post.ashymat_count += 1
                        post.sehmat_count = max(0, post.sehmat_count - 1)
                    status = "switched"
            else:
                # Add new reaction
                PostReaction.objects.create(user=user, post=post, reaction=reaction_type)
                if reaction_type == 'sehmat':
                    post.sehmat_count += 1
                else:
                    post.ashymat_count += 1
                status = "added"

            post.save()
            return JsonResponse({
                'status': 'success',
                'action': status,
                'sehmat_count': post.sehmat_count,
                'ashymat_count': post.ashymat_count
            })
        except Exception as e:
            return JsonResponse({"status": "error", "message": str(e)}, status=500)

@method_decorator([session_required], name='dispatch')        
class PoolVoteViewset(View):
    def post(self, request, option_id, *args, **kwargs):
        try:
            user = User.objects.get(id=request.session['user_id'])
            option = PollOption.objects.get(id=option_id)
            poll = option.poll

            if PollVote.objects.filter(poll=poll, user=user).exists():
                return JsonResponse({'error': 'Already voted'}, status=400)

            PollVote.objects.create(poll=poll, option=option, user=user)
            option.votes += 1
            option.save()

            return JsonResponse({
                'option_id': option.id,
                'votes': option.votes
            })   
        except:
            return redirect('/web-dashboard')

@method_decorator([session_required], name='dispatch')              
class VotePoolViewset(View):
    def post(self, request, *args, **kwargs):
        try:
            user = User.objects.get(id=request.session['user_id'])
            poll_id = request.POST.get("poll_id")
            option_id = request.POST.get("option_id")
            poll = get_object_or_404(Poll, id=poll_id)
            option = get_object_or_404(PollOption, id=option_id, poll=poll)
            if PollVote.objects.filter(poll=poll, user=user).exists():
                return JsonResponse({
                    "status": "error",
                    "message": "You already voted"
                })
            PollVote.objects.create(poll=poll,option=option,user=user)
            option.votes += 1
            option.save()
            return JsonResponse({
                "status": "success",
                "poll_id": poll.id,
                "results": {
                    opt.id: opt.votes for opt in poll.options.all()
                }
            })
        except:
            return redirect('/web-dashboard')
        
class LoginViewset(View):
    template_name = "website/login.html"

    def get(self, request):
        user_id = request.session.get('user_id')
        if user_id:
            try:
                user = User.objects.get(id=user_id)
                if user.role in ['admin', 'politician']:
                    return redirect('/web-dashboard/')
                return redirect('/')
            except User.DoesNotExist:
                pass
        return render(request, self.template_name)

    def post(self, request):

        form_type = request.POST.get("form_type")

        # ================= LOGIN =================
        if form_type == "login":
            contact_no = (request.POST.get('contact_no') or '').strip()
            password = (request.POST.get('password') or '').strip()

            if not contact_no or not password:
                messages.error(request, "Please enter mobile number and password")
                return redirect('/login/')

            try:
                user = User.objects.filter(contact_no=contact_no, password=password).order_by('-is_active', 'id').first()
                if not user:
                    raise User.DoesNotExist
                 # --- Rebuild session ---
                u = user  # shorthand
                request.session["user"] = {
                    "first_name": u.first_name,
                    "last_name": u.last_name,
                    "email": u.email,
                    "contact_no": u.contact_no,
                    "gender": u.gender or "",
                    "dob": str(u.dob) if u.dob else "",
                    "marital_status": u.marital_status,
                    "aadhaar_no": u.aadhaar or "",
                    "address": u.address or "",
                    "district": u.district or "",
                    "state": u.state or "",
                    "pin_code": u.pin_code or "",
                    "education": u.education or "",
                    "designation": u.designation or "",
                    "lang_hindi": u.lang_hindi,
                    "lang_english": u.lang_english,
                    "lang_other": u.lang_other,
                    "profession": u.profession or [],
                    "social_instagram": u.social_instagram or "",
                    "social_x": u.social_x or "",
                    "social_facebook": u.social_facebook or "",
                    "social_linkedin": u.social_linkedin or "",
                    "appointment_count": Appointment.objects.filter(user=u,status="approved").count(),
                    "complaints_count": Task.objects.filter(user=u,type="complaint").count(),
                    "suggestions_count": Task.objects.filter(user=u,type="suggestion").count(),
                }
                if u.profile_photo:
                    request.session["profile_photo"] = u.profile_photo.url

                # --- Profile completion % ---
                fields = [
                    u.first_name, u.email, u.contact_no, u.dob,
                    u.marital_status, u.aadhaar,
                    u.address, u.district, u.state, u.pin_code,
                    u.education, u.designation,
                    u.lang_hindi or u.lang_english or u.lang_other,
                    u.profession,
                    u.social_instagram or u.social_x or u.social_facebook or u.social_linkedin,
                    u.profile_photo,
                ]
                filled = sum(1 for f in fields if f)
                request.session["profile_completion"] = round((filled / len(fields)) * 100)
                if user.is_active:
                    request.session['user'] = UserSerializer(user,many=False).data
                    request.session['user']['is_politician'] = user.role == 'politician' or bool(user.party_name)
                    request.session['user_id'] = user.id
                    request.session['username'] = user.username
                    request.session['name'] = user.first_name + " " + user.last_name
                    request.session['designation'] = user.designation
                    request.session['profile_photo'] = user.profile_photo.url if user.profile_photo else ""
                    request.session['role'] = user.role
                    request.session['module_permissions'] = user.module_permissions or []
                    request.session['politician_id'] = user.politician_id

                    if user.role == 'photographer':
                        return redirect('/photographer-dashboard/')
                    elif user.role in ["user", ""]:
                        return redirect('/')
                    return redirect('/web-dashboard/')

                else:
                    messages.error(request, "Account inactive")
                    return redirect('/login/')

            except User.DoesNotExist:
                messages.error(request, "Invalid username or password")
                return redirect('/login/')

        elif form_type == "register":
            email = request.POST.get("email")
            password = request.POST.get("password")
            first_name = request.POST.get("first_name")
            last_name = request.POST.get("last_name")
            gender = request.POST.get("gender")
            aadhaar = request.POST.get("aadhaar")
            profile_photo = request.FILES.get("profile_photo")
            contact_no = request.POST.get("contact_no")

            # validation
            if User.objects.filter(contact_no=contact_no).exists():
                messages.error(request, "Contact number already exists")
                return redirect('/login/')
            if User.objects.filter(email=email).exists():
                messages.error(request, "Email already exists")
                return redirect('/login/')
            User.objects.create(
                email=email,
                password=password,
                first_name=first_name,
                last_name=last_name,
                gender=gender,
                aadhaar=aadhaar,
                profile_photo=profile_photo,
                role="user",
                contact_no=contact_no
            )

            messages.success(request, "Registration successful. Please login.")
            return redirect('/login/')


@method_decorator([session_required], name='dispatch')
class NotificationsView(View):
    def get(self, request):
        user = User.objects.get(id=request.session['user_id'])
        process_due_birthday_notifications()
        notifications = Notification.objects.filter(recipient=user).select_related("sender", "recipient").order_by("-id")
        users = User.objects.filter(is_active=True).order_by("first_name", "last_name")
        unread_ids = Notification.objects.filter(recipient=user, is_read=False).values_list("id", flat=True)

        if unread_ids:
            Notification.objects.filter(id__in=list(unread_ids)).update(is_read=True)

        template_name = "web-admin/notifications.html" if user.role in ["admin", "politician", "politician_staff"] else "website/notifications.html"

        return render(request, template_name, {
            "notifications": notifications,
            "users": users,
            "regions": Region.objects.filter(status=True).order_by("name"),
            "can_send_notification": user.role in ["admin", "politician"],
        })

    def post(self, request):
        sender = User.objects.get(id=request.session['user_id'])
        if sender.role not in ["admin", "politician"]:
            return redirect("notifications")

        recipients = []
        recipient_ids = request.POST.getlist("recipient_ids")
        recipient_group = (request.POST.get("recipient_group") or "").strip()
        module = request.POST.get("module") or "general"
        title = request.POST.get("title", "").strip()
        message = request.POST.get("message", "").strip()
        action_url = request.POST.get("action_url", "").strip()

        if recipient_ids:
            recipients.extend(User.objects.filter(id__in=recipient_ids, is_active=True))

        if recipient_group:
            if recipient_group == "all_users":
                recipients.extend(User.objects.filter(role="user", is_active=True))
            elif recipient_group == "all_politicians":
                recipients.extend(User.objects.filter(role="politician", is_active=True))
            elif recipient_group == "all_members":
                recipients.extend(User.objects.filter(is_active=True))
            elif recipient_group.startswith("region:"):
                region_id = recipient_group.split(":", 1)[1]
                recipients.extend(User.objects.filter(region_id=region_id, is_active=True))

        unique_recipients = []
        seen = set()
        for recipient in recipients:
            if recipient.id not in seen and recipient.id != sender.id:
                unique_recipients.append(recipient)
                seen.add(recipient.id)

        if title and message and unique_recipients:
            for recipient in unique_recipients:
                create_notification(
                    recipient=recipient,
                    sender=sender,
                    module=module,
                    title=title,
                    message=message,
                    action_url=action_url,
                )
            messages.success(request, f"Notification sent to {len(unique_recipients)} recipient(s).")
        elif title and message:
            messages.error(request, "Select at least one user or group.")

        return redirect("notifications")

@method_decorator([session_required], name='dispatch')        
class CalendarScheduleViewset(View):
    template_name = "website/calendar_schedule.html"

    def get(self, request, *args, **kwargs):
        user_id = request.session.get('user_id')
        try:
            user = User.objects.get(id=user_id)
            owner = effective_politician_for(user)
            today = dt.now()
            month = int(request.GET.get('month', today.month))
            year = int(request.GET.get('year', today.year))

            start_date = dt(year, month, 1).date()
            end_date = dt(year, month, monthrange(year, month)[1]).date()

            if user.role in ['politician', 'politician_staff']:
                appointments = Appointment.objects.filter(politician=owner)
            else:
                appointments = Appointment.objects.filter(user=user)

            monthly_appointments = appointments.filter(
                Q(visit_date__range=[start_date, end_date]) |
                Q(requested_visit_date__range=[start_date, end_date])
            ).order_by('visit_date', 'visit_time')

            upcoming_appointments = appointments.filter(
                Q(visit_date__gte=today.date()) |
                Q(visit_date__isnull=True, requested_visit_date__gte=today.date())
            ).order_by('visit_date', 'visit_time')[:6]

            # Today's approved appointments for PDF export
            if user.role in ['politician', 'politician_staff']:
                today_approved = Appointment.objects.filter(
                    politician=owner,
                    status='approved',
                    visit_date=today.date()
                ).select_related('user').prefetch_related('visitors').order_by('visit_time')
            else:
                today_approved = Appointment.objects.filter(
                    user=user,
                    status='approved',
                    visit_date=today.date()
                ).select_related('politician').prefetch_related('visitors').order_by('visit_time')

            context = {
                'today': today.date(),
                'month': month,
                'year': year,
                'appointments': monthly_appointments,
                'upcoming_appointments': upcoming_appointments,
                'monthly_count': monthly_appointments.count(),
                'upcoming_count': upcoming_appointments.count(),
                'user': user,
                'owner': owner,
                'today_approved': today_approved,
                'today_approved_count': today_approved.count(),
            }

            return render(request, self.template_name, context)
        except User.DoesNotExist:
            messages.error(request, "Invalid user session.")
            return redirect('/login/')

@method_decorator([session_required], name='dispatch')
class CalendarEventsAPI(View):
    def get(self, request):
        user_id = request.session.get('user_id')

        if not user_id:
            return JsonResponse([], safe=False)

        try:
            user = User.objects.get(id=user_id)
        except User.DoesNotExist:
            return JsonResponse([], safe=False)
        owner = effective_politician_for(user)

        if user.role in ['politician', 'politician_staff']:
            appointments = Appointment.objects.filter(politician=owner, status='approved')
        else:
            appointments = Appointment.objects.filter(user=user, status='approved')

        events = []
        
        # 1. Add Appointments
        for appointment in appointments:
            event_date = appointment.visit_date or appointment.requested_visit_date
            if not event_date:
                continue

            start_time = appointment.visit_time or dt.strptime("09:00", "%H:%M").time()
            start_datetime = dt.combine(event_date, start_time)
            end_datetime = start_datetime + timedelta(minutes=appointment.duration or 60)

            color = '#ca8a04'  # gold — only approved shown

            title = appointment.purpose.strip() if appointment.purpose else (
                f"Appointment with {appointment.politician.first_name}" if user.role not in ['politician', 'politician_staff']
                else f"Appointment with {appointment.user.first_name}"
            )

            events.append({
                "id": f"appointment_{appointment.id}",
                "title": title,
                "start": start_datetime.strftime("%Y-%m-%dT%H:%M:%S"),
                "end": end_datetime.strftime("%Y-%m-%dT%H:%M:%S"),
                "backgroundColor": color,
                "borderColor": color,
                "type": "appointment",
                "status": appointment.status,
                "priority": appointment.priority,
                "location": appointment.requested_location or "",
                "final_location": appointment.location or "",
                "visitor_count": appointment.total_persons,
                "purpose": appointment.purpose or "",
                "description": appointment.purpose or "",
                "visit_time": appointment.visit_time.strftime("%H:%M") if appointment.visit_time else "",
                "editable": False,
                "display": "block"
            })

        # 2. Add Schedules
        schedules = Schedule.objects.filter(user=user)
        for schedule in schedules:
            if not schedule.date:
                continue
            
            color = schedule.color()
            
            events.append({
                "id": f"schedule_{schedule.id}",
                "title": schedule.title or "Untitled Event",
                "start": schedule.start_datetime.strftime("%Y-%m-%dT%H:%M:%S"),
                "end": schedule.end_datetime.strftime("%Y-%m-%dT%H:%M:%S"),
                "backgroundColor": color,
                "borderColor": color,
                "type": "schedule",
                "schedule_type": schedule.schedule_type,
                "category": schedule.category,
                "status": schedule.status,
                "priority": schedule.priority,
                "location": schedule.location,
                "description": schedule.description,
                "editable": True,
                "display": "block"
            })

        return JsonResponse(events, safe=False)

@method_decorator([session_required], name='dispatch')
class AppointmentCalendarEventsAPI(View):
    def get(self, request):
        user_id = request.session.get('user_id')
        if not user_id:
            return JsonResponse([], safe=False)

        try:
            user = User.objects.get(id=user_id)
        except User.DoesNotExist:
            return JsonResponse([], safe=False)
        owner = effective_politician_for(user)

        if user.role in ['politician', 'politician_staff']:
            appointments = Appointment.objects.filter(politician=owner)
        else:
            appointments = Appointment.objects.filter(user=user)

        events = []
        for appointment in appointments:
            appointment_date = appointment.visit_date or appointment.requested_visit_date
            if not appointment_date:
                continue

            if appointment.visit_time:
                start_dt = dt.combine(appointment_date, appointment.visit_time)
                end_dt = start_dt + timedelta(minutes=appointment.duration or 30)
                all_day = False
            else:
                start_dt = appointment_date
                end_dt = appointment_date + timedelta(days=1)
                all_day = True

            participant = appointment.user if user.role in ['politician', 'politician_staff'] else appointment.politician
            title = appointment.purpose or f"Appointment with {participant.first_name} {participant.last_name}"
            if appointment.status != 'approved':
                title = f"[{appointment.status.capitalize()}] {title}"

            color = '#22c55e' if appointment.status == 'approved' else ('#f97316' if appointment.status == 'pending' else '#ef4444')
            events.append({
                'id': appointment.id,
                'title': title,
                'start': start_dt.isoformat(),
                'end': end_dt.isoformat(),
                'allDay': all_day,
                'backgroundColor': color,
                'borderColor': color,
                'textColor': '#ffffff',
                'status': appointment.status,
                'location': appointment.location or appointment.requested_location,
                'description': appointment.purpose or '',
            })

        return JsonResponse(events, safe=False)

@method_decorator([session_required, admin_or_politician_required], name='dispatch')
class ScheduleCreateView(View):
    def post(self, request):
        user = User.objects.get(id=request.session.get('user_id'))
        
        is_ajax = request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.POST.get('ajax') == 'true'

        date = request.POST.get('date')
        start_time = request.POST.get('start_time')
        end_time = request.POST.get('end_time')
        duration = int(request.POST.get('duration', 60))

        if not date or not start_time:
            if is_ajax:
                return JsonResponse({'status': 'error', 'message': 'Date and start time are required.'}, status=400)
            messages.error(request, "Date and start time are required.")
            return redirect('/calendar/')

        try:
            if len(start_time.split(':')) > 2:
                start_time = ':'.join(start_time.split(':')[:2])
            start_dt = dt.strptime(f"{date} {start_time}", "%Y-%m-%d %H:%M")
            
            if end_time:
                if len(end_time.split(':')) > 2:
                    end_time = ':'.join(end_time.split(':')[:2])
                end_dt = dt.strptime(f"{date} {end_time}", "%Y-%m-%d %H:%M")
            else:
                end_dt = start_dt + timedelta(minutes=duration)
        except Exception as e:
            if is_ajax:
                return JsonResponse({'status': 'error', 'message': f'Invalid date or time format: {str(e)}'}, status=400)
            messages.error(request, "Invalid date or time format.")
            return redirect('/calendar/')

        if end_dt <= start_dt:
            if is_ajax:
                return JsonResponse({'status': 'error', 'message': 'End time must be after start time.'}, status=400)
            messages.error(request, "End time must be after start time.")
            return redirect('/calendar/')

        schedule = Schedule.objects.create(
            user=user,
            title=request.POST.get('title', 'Untitled Event'),
            schedule_type=request.POST.get('schedule_type', 'event'),
            category=request.POST.get('category', 'General'),
            status=request.POST.get('status', 'occupied'),
            priority=request.POST.get('priority', 'medium'),
            date=date,
            location=request.POST.get('location', ''),
            description=request.POST.get('description', ''),
            start_datetime=start_dt,
            end_datetime=end_dt
        )
        
        if is_ajax:
            return JsonResponse({
                'status': 'success',
                'message': 'Schedule created successfully',
                'event': {
                    'id': f"schedule_{schedule.id}",
                    'title': schedule.title,
                    'start': schedule.start_datetime.strftime("%Y-%m-%dT%H:%M:%S"),
                    'end': schedule.end_datetime.strftime("%Y-%m-%dT%H:%M:%S"),
                    'backgroundColor': schedule.color(),
                    'borderColor': schedule.color(),
                    'type': 'schedule',
                    'schedule_type': schedule.schedule_type,
                    'category': schedule.category,
                    'status': schedule.status,
                    'priority': schedule.priority,
                    'location': schedule.location,
                    'description': schedule.description,
                }
            })
            
        messages.success(request, "Schedule created successfully")
        return redirect('/calendar/')

@method_decorator([session_required, admin_or_politician_required], name='dispatch')
class ScheduleUpdateView(View):
    def post(self, request, pk):
        user = User.objects.get(id=request.session.get('user_id'))
        try:
            schedule = Schedule.objects.get(id=pk, user=user)
        except Schedule.DoesNotExist:
            return JsonResponse({'status': 'error', 'message': 'Schedule event not found.'}, status=404)

        # Handle drag-and-drop or resize AJAX request
        is_json = request.content_type == 'application/json'
        
        if is_json:
            data = json.loads(request.body)
            start_str = data.get('start')
            end_str = data.get('end')
            
            if start_str:
                start_str = start_str.split('+')[0].split('Z')[0]
                start_dt = dt.fromisoformat(start_str)
                schedule.start_datetime = start_dt
                schedule.date = start_dt.date()
                
            if end_str:
                end_str = end_str.split('+')[0].split('Z')[0]
                end_dt = dt.fromisoformat(end_str)
                schedule.end_datetime = end_dt
                
            schedule.save()
            return JsonResponse({
                'status': 'success',
                'message': 'Schedule updated successfully',
                'event': {
                    'id': f"schedule_{schedule.id}",
                    'title': schedule.title,
                    'start': schedule.start_datetime.strftime("%Y-%m-%dT%H:%M:%S"),
                    'end': schedule.end_datetime.strftime("%Y-%m-%dT%H:%M:%S"),
                    'backgroundColor': schedule.color(),
                    'borderColor': schedule.color(),
                }
            })
        
        # Handle regular form POST update
        date = request.POST.get('date')
        start_time = request.POST.get('start_time')
        end_time = request.POST.get('end_time')
        duration = int(request.POST.get('duration', 60))

        if not date or not start_time:
            messages.error(request, "Date and start time are required.")
            return redirect('/calendar/')

        try:
            if len(start_time.split(':')) > 2:
                start_time = ':'.join(start_time.split(':')[:2])
            start_dt = dt.strptime(f"{date} {start_time}", "%Y-%m-%d %H:%M")
            
            if end_time:
                if len(end_time.split(':')) > 2:
                    end_time = ':'.join(end_time.split(':')[:2])
                end_dt = dt.strptime(f"{date} {end_time}", "%Y-%m-%d %H:%M")
            else:
                end_dt = start_dt + timedelta(minutes=duration)
        except Exception as e:
            messages.error(request, "Invalid date or time format.")
            return redirect('/calendar/')

        if end_dt <= start_dt:
            messages.error(request, "End time must be after start time.")
            return redirect('/calendar/')

        schedule.title = request.POST.get('title', schedule.title)
        schedule.schedule_type = request.POST.get('schedule_type', schedule.schedule_type)
        schedule.category = request.POST.get('category', schedule.category)
        schedule.status = request.POST.get('status', schedule.status)
        schedule.priority = request.POST.get('priority', schedule.priority)
        schedule.date = date
        schedule.location = request.POST.get('location', '')
        schedule.description = request.POST.get('description', '')
        schedule.start_datetime = start_dt
        schedule.end_datetime = end_dt
        schedule.save()

        messages.success(request, "Schedule updated successfully")
        return redirect('/calendar/')

@method_decorator([session_required, admin_or_politician_required], name='dispatch')
class ScheduleDeleteView(View):
    def post(self, request, pk):
        user = User.objects.get(id=request.session.get('user_id'))
        try:
            schedule = Schedule.objects.get(id=pk, user=user)
            schedule.delete()
            is_ajax = request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.POST.get('ajax') == 'true'
            if is_ajax:
                return JsonResponse({'status': 'success', 'message': 'Schedule deleted successfully'})
            messages.success(request, "Schedule deleted successfully")
        except Schedule.DoesNotExist:
            if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                return JsonResponse({'status': 'error', 'message': 'Event not found or access denied.'}, status=404)
            messages.error(request, "Event not found or access denied.")
        return redirect('/calendar/')


@method_decorator([session_required], name='dispatch')
class TodayApprovedAppointmentsPDFAPI(View):
    """Returns today's approved appointments as JSON for client-side PDF generation."""
    def get(self, request):
        user_id = request.session.get('user_id')
        if not user_id:
            return JsonResponse({'error': 'Unauthorized'}, status=403)
        try:
            user = User.objects.get(id=user_id)
        except User.DoesNotExist:
            return JsonResponse({'error': 'User not found'}, status=404)

        owner = effective_politician_for(user)
        today = dt.now().date()

        # Date can be overridden via query param for flexibility
        date_str = request.GET.get('date')
        if date_str:
            try:
                today = dt.strptime(date_str, '%Y-%m-%d').date()
            except ValueError:
                pass

        if user.role in ['politician', 'politician_staff']:
            appointments = Appointment.objects.filter(
                politician=owner,
                status='approved',
                visit_date=today
            ).select_related('user').prefetch_related('visitors').order_by('visit_time')
        else:
            appointments = Appointment.objects.filter(
                user=user,
                status='approved',
                visit_date=today
            ).select_related('user', 'politician').prefetch_related('visitors').order_by('visit_time')

        data = []
        for i, appt in enumerate(appointments, start=1):
            time_str = appt.visit_time.strftime('%I:%M%p') if appt.visit_time else 'TBD'
            
            requester = appt.user
            name_str = f'{requester.first_name} {requester.last_name}'.strip()
            name_parts = [name_str]
            if requester.designation:
                name_parts.append(requester.designation)
            if requester.contact_no:
                name_parts.append(f'Mob.{requester.contact_no}')
                
            meeting_text = '\n'.join(name_parts)

            venue = appt.location or appt.requested_location or 'TBD'
            data.append({
                'sl_no': i,
                'time': time_str,
                'meeting': meeting_text,
                'venue': venue,
                'connect_via': appt.connect_via or '',
                'reference': appt.reference or '',
                'duration': appt.duration or 0,
                'total_persons': appt.total_persons or 1,
            })

        # Politician info for header
        politician_name = f'{owner.first_name} {owner.last_name}'.strip()
        designation = owner.designation or owner.party_designation or ''
        ministry = owner.ministry_display_name or ''

        return JsonResponse({
            'date': today.strftime('%d %B, %Y'),
            'date_day': today.strftime('%A'),
            'politician_name': politician_name,
            'designation': designation,
            'ministry': ministry,
            'appointments': data,
        })

@method_decorator([session_required], name='dispatch')
class UserDashboardView(View):
    template_name = "website/user_dashboard.html"

    def get(self, request, *args, **kwargs):
        try:
            user = User.objects.get(id=request.session['user_id']) 
            context = {
                'user': user,
                'appointments_count': Appointment.objects.filter(user=user).count(),
                'complaints_count': Task.objects.filter(user=user, type='complaint').count(),
                'suggestions_count': Task.objects.filter(user=user, type='suggestion').count(),
                'recent_appointments': Appointment.objects.filter(user=user).order_by('-created_at')[:5],
                'recent_complaints': Task.objects.filter(user=user, type='complaint').order_by('-created_at')[:5],
                'recent_suggestions': Task.objects.filter(user=user, type='suggestion').order_by('-created_at')[:5],
            }
            return render(request, self.template_name, context)
        except Exception as e:
            return redirect('/login/')

@method_decorator([session_required, admin_or_politician_required], name='dispatch')
class DashboardViewset(View):
    get_template = "web-admin/dashboard.html"

    def get(self, request, *args, **kwargs):
        context = {}
        return render(request, self.get_template, context)
    
class RequestsViewset(View):
    get_template = "web-admin/requests.html"

    def get(self, request, *args, **kwargs):
        context = {}
        return render(request, self.get_template, context)


@method_decorator([session_required, admin_or_politician_required], name='dispatch')
class SuggestionManagementView(View):
    template_name = "web-admin/suggestion_management.html"

    def get(self, request):
        try:
            user = User.objects.get(id=request.session['user_id'])
            owner = effective_politician_for(user)

            suggestions = Task.objects.filter(type='suggestion')
            if user.role in ["politician", "politician_staff"]:
                suggestions = suggestions.filter(Q(officer_incharge=owner) | Q(officer_incharge__politician=owner))

            suggestions = suggestions.select_related(
                'region', 'officer_incharge', 'user'
            ).prefetch_related("replies", "attachment_img").order_by('-id')

            regions = Region.objects.all()
            users = politician_team_queryset(owner) if user.role in ["politician", "politician_staff"] else User.objects.all()

            total_count = suggestions.count()
            pending_count = suggestions.filter(status=True).count()
            completed_count = suggestions.filter(status=False).count()
            high_priority_count = suggestions.filter(status=True, priority="high").count()

            context = {
                "suggestions": suggestions,
                "regions": regions,
                "users": users,
                "total_count": total_count,
                "pending_count": pending_count,
                "completed_count": completed_count,
                "high_priority_count": high_priority_count,
            }

            return render(request, self.template_name, context)

        except Exception as e:
            import traceback
            traceback.print_exc()
            print("Error in SuggestionManagementView GET:", e)
            return redirect('/login/')


    def post(self, request):
        try:
            user = User.objects.get(id=request.session['user_id'])
            owner = effective_politician_for(user)
            task_id = request.POST.get("task_id")
            if task_id:
                task = get_object_or_404(Task, id=task_id, type="suggestion")

                if user.role in ["politician", "politician_staff"]:
                    if task.officer_incharge_id != owner.id and task.officer_incharge.politician_id != owner.id:
                        messages.error(request, "You do not have permission to update this suggestion.")
                        return redirect("suggestion_management")

                    reply_description = request.POST.get("reply_description", "").strip()
                    reply_document = request.FILES.get("reply_document")
                    is_first_reply = not task.replies.exists()

                    if is_first_reply and (not reply_description or not reply_document):
                        messages.error(request, "First reply requires both description and attachment.")
                        return redirect("suggestion_management")

                    if (not is_first_reply) and (not reply_description and not reply_document):
                        messages.error(request, "Add a description or attachment to send a reply.")
                        return redirect("suggestion_management")

                    task.priority = request.POST.get("priority") or task.priority
                    if request.POST.get("delivery_date"):
                        task.delivery_date = request.POST.get("delivery_date")
                    if request.POST.get("officer_incharge"):
                        task.officer_incharge_id = request.POST.get("officer_incharge")
                    
                    new_progress = request.POST.get("progress")
                    if new_progress is not None:
                        task.progress = int(new_progress)
                    if "status" in request.POST:
                        task.status = request.POST.get("status") == "1"
                    else:
                        if task.progress == 100:
                            task.status = False

                    task.is_reviewed = True
                    task.update_by = user
                    task.save()

                    if reply_description or reply_document:
                        SuggestionReply.objects.create(
                            task=task,
                            description=reply_description or "",
                            document=reply_document,
                            progress=task.progress,
                            update_by=user
                        )

                    if not task.status:
                        notify_task_update(
                            task,
                            "suggestion",
                            "Suggestion closed",
                            f"Suggestion '{task.title}' received a reply and is marked closed.",
                            sender=user,
                        )
                    else:
                        notify_task_update(
                            task,
                            "suggestion",
                            "Suggestion progress updated",
                            f"Suggestion '{task.title}' received a new progress update.",
                            sender=user,
                        )
                    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                        return JsonResponse({"status": "success", "message": "Suggestion updated successfully."})
                    messages.success(request, "Suggestion updated successfully.")
                    return redirect("suggestion_management")

                if task.is_reviewed:
                    reply_description = request.POST.get("reply_description") or request.POST.get("description")
                    officer_id = request.POST.get("officer_incharge") or task.officer_incharge_id
                    task.officer_incharge = User.objects.get(id=officer_id)
                    new_progress = request.POST.get("progress")
                    if new_progress is not None:
                        task.progress = int(new_progress)
                    if "status" in request.POST:
                        task.status = request.POST.get("status") == "1"
                    task.save()

                    if reply_description or request.FILES.get("document"):
                        SuggestionReply.objects.create(
                            task=task,
                            description=reply_description or "",
                            document=request.FILES.get("document"),
                            progress=task.progress,
                            update_by=user
                        )
                    notify_task_update(
                        task,
                        "suggestion",
                        "Suggestion updated",
                        f"Suggestion '{task.title}' received a new reply.",
                        sender=user,
                    )
                else:
                    task.title = request.POST.get("title") or task.title
                    task.description = request.POST.get("description") or task.description
                    task.priority = request.POST.get("priority") or task.priority
                    task.progress = request.POST.get("progress") or task.progress
                    task.region_id = request.POST.get("region") or task.region_id
                    task.officer_incharge_id = request.POST.get("officer_incharge") or task.officer_incharge_id

                    if request.POST.get("start_date"):
                        task.start_date = request.POST.get("start_date")

                    if request.POST.get("delivery_date"):
                        task.delivery_date = request.POST.get("delivery_date")

                    if request.FILES.get("document"):
                        task.document = request.FILES.get("document")

                    if "status" in request.POST:
                        task.status = request.POST.get("status") == "1"
                    task.is_reviewed = True
                    task.update_by = user
                    task.save()
                    notify_task_update(
                        task,
                        "suggestion",
                        "Suggestion submitted for action",
                        f"Suggestion '{task.title}' is now assigned and under review.",
                        sender=user,
                    )

                if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                    return JsonResponse({"status": "success", "message": "Suggestion updated successfully"})
                messages.success(request, "Suggestion updated successfully")
            else:
                officer_incharge_id = request.POST.get("officer_incharge") or owner.id
                status_val = request.POST.get("status") == "1" if "status" in request.POST else True
                created_task = Task.objects.create(
                    user_id=owner.id if user.role in ["politician", "politician_staff"] else user.id,
                    type="suggestion",
                    priority=request.POST.get("priority") or None,
                    title=request.POST.get("title"),
                    description=request.POST.get("description"),
                    progress=request.POST.get("progress") or 0,
                    region_id=request.POST.get("region"),
                    officer_incharge_id=officer_incharge_id,
                    start_date=request.POST.get("start_date") or dt.now().date(),
                    delivery_date=request.POST.get("delivery_date") or None,
                    document=request.FILES.get("document"),
                    status=status_val,
                )
                for img in request.FILES.getlist("images"):
                    task_attachments.objects.create(task=created_task, document=img)
                notify_task_submission(created_task, "suggestion", "suggestion")
                if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                    return JsonResponse({"status": "success", "message": "Suggestion created successfully"})
                messages.success(request, "Suggestion created successfully")

            return redirect("suggestion_management")

        except Exception as e:
            import traceback
            traceback.print_exc()
            print("Error in SuggestionManagementView POST:", e)
            return redirect('/login/')

@method_decorator([session_required, admin_or_politician_required], name='dispatch')        
class SuggestionDeleteView(View):

    def post(self, request, pk):
        user = User.objects.get(id=request.session['user_id'])
        qs = Task.objects.filter(id=pk, type="suggestion")
        if user.role in ["politician", "politician_staff"]:
            qs = qs.filter(officer_incharge=effective_politician_for(user))
        if qs.exists():
            qs.delete()
        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return JsonResponse({"status": "success", "message": "Suggestion archived successfully."})
        messages.success(request, "Suggestion deleted successfully")

        return redirect("suggestion_management")        

@method_decorator([session_required, admin_required], name='dispatch')
class CategoryManagementViewset(View):
    get_template = "web-admin/category_management.html"

    def get(self, request, *args, **kwargs):
        categories = Category.objects.all().order_by('-created_at')
        context = {'categories': categories}
        return render(request, self.get_template, context)
    
    def post(self, request, *args, **kwargs):
        name = request.POST.get('category')
        description = request.POST.get('description')
        status = request.POST.get('status') 
        category_id = request.POST.get("category_id")

        if category_id:
            category = Category.objects.get(id=category_id)
            category.name = name
            category.description = description
            category.status = bool(int(status))
            category.save()

            messages.success(request, "Category updated successfully.")
        else:
            Category.objects.create(
                name=name,
                description=description,
                status=bool(int(status))
            )

            messages.success(request, "Category created successfully.")

        return redirect('/category-management/')

@method_decorator([session_required, admin_required], name='dispatch')    
class CategoryDeleteView(View):
    def get(self, request, id, *args, **kwargs):
        category = get_object_or_404(Category, id=id)
        category.delete()
        messages.success(request, "Category deleted successfully.")
        return redirect('/category-management/')    

@method_decorator([session_required], name='dispatch')
class LetterManagementViewset(View):
    get_template = "web-admin/letter_management.html"

    def get(self, request, *args, **kwargs):
        context = {}
        return render(request, self.get_template, context)


@method_decorator([session_required], name='dispatch')
class CreateNewViewset(View):
    get_template = "web-admin/create_new.html"

    def get(self, request, *args, **kwargs):
        context = {}
        return render(request, self.get_template, context)


@method_decorator([session_required], name='dispatch')
class CreateReportViewset(View):    
    template_name = "web-admin/create_report.html"    

    def get(self, request):
        context = {}
        return render(request, self.template_name)


@method_decorator([session_required], name='dispatch')
class LogoutViewset(View):
    def get(self, request, *args, **kwargs):
        request.session.flush()
        return redirect('/')


@method_decorator([session_required,admin_required], name='dispatch')
class RegionManagementView(View):
    template_name = "web-admin/region_managment.html"

    def get(self, request, *args, **kwargs):
        try:
            user = User.objects.get(id=request.session['user_id'])

            regions = Region.objects.all().order_by("-created_at")
            context = {
                "regions": regions
            }
            return render(request, self.template_name, context)
        except:
            return redirect('/login/')

    def post(self, request, *args, **kwargs):
        try:
            user = User.objects.get(id=request.session['user_id'])
            region_id = request.POST.get("region_id")
            name = request.POST.get("name")
            description = request.POST.get("description")
            status = request.POST.get("status") == "1"

            if region_id:
                region = get_object_or_404(Region, id=region_id)
                region.name = name
                region.description = description
                region.status = status
                region.save()
            else:
                Region.objects.create(
                    name=name,
                    description=description,
                    status=status
                )

            return redirect("region_management")
        except:
            return redirect('/login/')
        

@method_decorator([session_required,admin_required], name='dispatch')
class RegionDeleteView(View):
    def post(self, request, id, *args, **kwargs):
        Region.objects.filter(id=id).delete()
        return redirect("region_management")        


@method_decorator([session_required,admin_or_politician_required], name='dispatch')        
class AgendaManagementView(View):
    template_name = "web-admin/agenda_management.html"

    def get(self, request, *args, **kwargs):
        try:
            user = User.objects.get(id=request.session['user_id'])
            owner = effective_politician_for(user)
            agendas = Task.objects.filter(type="agenda")
            if user.role in ["politician", "politician_staff"]:
                agendas = agendas.filter(Q(officer_incharge=owner) | Q(officer_incharge__politician=owner))
            agendas = agendas.select_related("user", "region", "officer_incharge").prefetch_related(
                "replies",
                "replies__update_by",
                "replies__attachments",
                "attachment_img",
            ).order_by("-created_at")
            regions = Region.objects.all()
            users = politician_team_queryset(owner) if user.role in ["politician", "politician_staff"] else User.objects.all()
            top_agendas = list(agendas.filter(type="agenda")[:5])

            total_count = agendas.count()
            pending_count = agendas.filter(status=True).count()
            completed_count = agendas.filter(status=False).count()
            high_priority_count = agendas.filter(status=True, priority="high").count()

            context = {
                "agendas": agendas,
                "top_agendas": top_agendas,
                "top_agenda_count": len(top_agendas),
                "total_count": total_count,
                "pending_count": pending_count,
                "completed_count": completed_count,
                "high_priority_count": high_priority_count,
                "regions": regions,
                "users": users,
                "type": "Agenda",
                "owner_region": getattr(owner, "region", None),
                "owner": owner
            }
            return render(request, self.template_name, context)
        except Exception as e:
            messages.error(request, f"An error occurred: {str(e)}")
            return redirect('/login/')

    def post(self, request, *args, **kwargs):
        try:
            user = User.objects.get(id=request.session['user_id'])
            owner = effective_politician_for(user)
            agenda_id = request.POST.get("agenda_id")
            
            if agenda_id:
                task = get_object_or_404(Task, id=agenda_id, type="agenda")

                if task.user_id != owner.id:
                    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                        return JsonResponse({"status": "error", "message": "You do not have permission to update this agenda."}, status=403)
                    messages.error(request, "You do not have permission to update this agenda.")
                    return redirect("agenda_management")

                # Update main fields
                task.title = request.POST.get("title") or task.title
                # Only keep original description if no new one is provided. The new one becomes a reply.
                # Actually, do NOT overwrite the main description!
                task.priority = request.POST.get("priority") or task.priority
                task.progress = request.POST.get("progress") or task.progress
                task.region_id = request.POST.get("region") or task.region_id
                task.officer_incharge_id = request.POST.get("officer_incharge") or task.officer_incharge_id
                task.status = request.POST.get("status") == "1"
                
                if request.POST.get("start_date"):
                    task.start_date = request.POST.get("start_date")
                if request.POST.get("delivery_date"):
                    task.delivery_date = request.POST.get("delivery_date")
                    
                task.update_by = user
                task.is_reviewed = True
                task.save()

                # Process progress update (reply)
                reply_description = request.POST.get("reply_description", "").strip() or request.POST.get("description", "").strip()
                
                # Check for reply_document first, if none, use document
                reply_docs = request.FILES.getlist("reply_document")
                if not reply_docs:
                    reply_docs = request.FILES.getlist("document")

                if reply_description or reply_docs:
                    reply_main_doc = reply_docs[0] if reply_docs else None
                    reply = SuggestionReply.objects.create(
                        task=task,
                        description=reply_description,
                        document=reply_main_doc,
                        progress=task.progress,
                        update_by=user
                    )
                    if len(reply_docs) > 1:
                        for r_doc in reply_docs[1:]:
                            SuggestionReplyAttachment.objects.create(reply=reply, document=r_doc)

                    notify_task_update(
                        task,
                        "agenda",
                        "Agenda Progress Updated",
                        f"Agenda '{task.title}' received a new progress update.",
                        sender=user,
                    )
                    notify_task_update(
                        task,
                        "agenda",
                        "Agenda Details Updated",
                        f"Agenda '{task.title}' has been updated.",
                        sender=user,
                    )
                
                messages.success(request, "Agenda updated successfully.")

            else:
                officer_id = request.POST.get("officer_incharge") or user.id
                requested_type = "agenda"
                top_count = Task.objects.filter(
                    officer_incharge_id=officer_id,
                    type="agenda",
                ).count()
                
                # Check top agendas limit
                if top_count >= 50: # Increased limit since they want to use it
                    pass

                title = request.POST.get("title")
                if not title:
                    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                        return JsonResponse({"status": "error", "message": "Agenda Title is required."}, status=400)
                    messages.error(request, "Agenda Title is required.")
                    return redirect("agenda_management")

                created_task = Task.objects.create(
                    user_id=owner.id,
                    type=requested_type,
                    priority=request.POST.get("priority"),
                    title=request.POST.get("title"),
                    description=request.POST.get("description"),
                    progress=request.POST.get("progress") or 0,
                    region_id=request.POST.get("region"),
                    officer_incharge_id=officer_id,
                    status=request.POST.get("status") == "1",
                    start_date=request.POST.get("start_date") or dt.now().date(),
                    delivery_date=request.POST.get("delivery_date") or None,
                )
                
                docs = request.FILES.getlist("document")
                if docs:
                    created_task.document = docs[0]
                    created_task.save()
                    if len(docs) > 1:
                        for doc in docs[1:]:
                            task_attachments.objects.create(task=created_task, document=doc)

                notify_task_submission(created_task, created_task.type, created_task.type)
                messages.success(request, "Agenda created successfully.")

            if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                return JsonResponse({"status": "success", "message": "Agenda updated successfully." if agenda_id else "Agenda created successfully."})
            return redirect("agenda_management")
        except Exception as e:
            if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                return JsonResponse({"status": "error", "message": str(e)}, status=500)
            messages.error(request, f"An error occurred: {str(e)}")
            return redirect("agenda_management")


@method_decorator([session_required,admin_or_politician_required], name='dispatch')        
class DevelopmentManagementView(View):
    template_name = "web-admin/development_management.html"

    def get(self, request, *args, **kwargs):
        try:
            user = User.objects.get(id=request.session['user_id'])
            owner = effective_politician_for(user)
            agendas = Task.objects.filter(type="development")
            if user.role in ["politician", "politician_staff"]:
                agendas = agendas.filter(Q(officer_incharge=owner) | Q(officer_incharge__politician=owner))
            agendas = agendas.select_related("user", "region", "officer_incharge").prefetch_related(
                "replies",
                "replies__update_by",
                "replies__attachments",
                "attachment_img",
            ).order_by("-created_at")
            regions = Region.objects.all()
            users = politician_team_queryset(owner) if user.role in ["politician", "politician_staff"] else User.objects.all()

            total_count = agendas.count()
            pending_count = agendas.filter(status=True).count()
            completed_count = agendas.filter(status=False).count()
            high_priority_count = agendas.filter(status=True, priority="high").count()

            context = {
                "agendas": agendas,
                "regions": regions,
                "users": users,
                "type": "Development",
                "total_count": total_count,
                "pending_count": pending_count,
                "completed_count": completed_count,
                "high_priority_count": high_priority_count,
            }
            return render(request, self.template_name, context)
        except Exception as e:
            messages.error(request, f"An error occurred: {str(e)}")
            return redirect('/login/')

    def post(self, request, *args, **kwargs):
        try:
            user = User.objects.get(id=request.session['user_id'])
            owner = effective_politician_for(user)
            agenda_id = request.POST.get("agenda_id")
            if agenda_id:
                task = get_object_or_404(Task, id=agenda_id, type="development")

                if user.role in ["politician", "politician_staff"]:
                    if task.user_id != owner.id:
                        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                            return JsonResponse({"status": "error", "message": "You do not have permission to update this development."}, status=403)
                        messages.error(request, "You do not have permission to update this development.")
                        return redirect("development_management")

                    reply_description = request.POST.get("reply_description", "").strip()
                    reply_document = request.FILES.get("reply_document")

                    if not reply_description and not reply_document:
                        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                            return JsonResponse({"status": "error", "message": "Add a description or attachment to update development progress."}, status=400)
                        messages.error(request, "Add a description or attachment to update development progress.")
                        return redirect("development_management")

                    
                    reply_docs = request.FILES.getlist("reply_document")
                    docs = request.FILES.getlist("document")
                    
                    if reply_description or reply_docs or docs:
                        reply_main_doc = reply_docs[0] if reply_docs else (docs[0] if docs else None)
                        reply = SuggestionReply.objects.create(
                            task=task,
                            description=reply_description or "",
                            document=reply_main_doc,
                            progress=task.progress,
                            update_by=user
                        )
                        
                        if len(reply_docs) > 1:
                            for r_doc in reply_docs[1:]:
                                SuggestionReplyAttachment.objects.create(reply=reply, document=r_doc)
                        if not reply_docs and len(docs) > 1:
                            for doc in docs[1:]:
                                SuggestionReplyAttachment.objects.create(reply=reply, document=doc)
                    
                    task.progress = request.POST.get("progress") or task.progress
                    task.status = request.POST.get("status") == "1"
                    if request.POST.get("delivery_date"):
                        task.delivery_date = request.POST.get("delivery_date")
                    if request.POST.get("officer_incharge"):
                        task.officer_incharge_id = request.POST.get("officer_incharge")
                    task.update_by = user
                    task.is_reviewed = True
                    task.save()
                    notify_task_update(
                        task,
                        "development",
                        "Development updated",
                        f"Development '{task.title}' received a new progress update.",
                        sender=user,
                    )
                    messages.success(request, "Development progress updated successfully.")
                    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                        return JsonResponse({"status": "success", "message": "Development progress updated successfully."})
                    return redirect("development_management")

                data = {
                    "user_id": owner.id if user.role in ["politician", "politician_staff"] else user.id,
                    "type": "development",
                    "priority": request.POST.get("priority") or task.priority,
                    "title": request.POST.get("title") or task.title,
                    "description": request.POST.get("description") or task.description,
                    "progress": request.POST.get("progress") or task.progress,
                    "region_id": request.POST.get("region") or task.region_id,
                    "officer_incharge_id": request.POST.get("officer_incharge") or task.officer_incharge_id,
                    "status": request.POST.get("status") == "1",
                }

                if request.POST.get("start_date"):
                    data["start_date"] = request.POST.get("start_date")
                
                if request.POST.get("delivery_date"):
                    data["delivery_date"] = request.POST.get("delivery_date")

                docs = request.FILES.getlist("document")
                if docs:
                    data["document"] = docs[0]

                if task.is_reviewed:
                    reply_description = request.POST.get("reply_description", "").strip() or request.POST.get("description", "").strip()
                    reply_docs = request.FILES.getlist("reply_document")
                    if not reply_docs:
                        reply_docs = request.FILES.getlist("document")

                    if reply_description or reply_docs:
                        reply_main_doc = reply_docs[0] if reply_docs else None
                        reply = SuggestionReply.objects.create(
                            task=task,
                            description=reply_description,
                            document=reply_main_doc,
                            progress=task.progress,
                            update_by=user
                        )
                        if len(reply_docs) > 1:
                            for r_doc in reply_docs[1:]:
                                SuggestionReplyAttachment.objects.create(reply=reply, document=r_doc)
                    task.progress = request.POST.get("progress") or task.progress
                    task.save()
                    notify_task_update(
                        task,
                        "development",
                        "Development updated",
                        f"Development '{task.title}' received a new update.",
                        sender=user,
                    )
                else:
                    data["is_reviewed"] = True
                    data["update_by_id"] = user.id
                    Task.objects.filter(id=agenda_id).update(**data)
                    task = Task.objects.get(id=agenda_id)
                    if len(docs) > 1:
                        for doc in docs[1:]:
                            task_attachments.objects.create(task=task, document=doc)
                    notify_task_update(
                        task,
                        "development",
                        "Development details updated",
                        f"Development '{task.title}' has been updated for action.",
                        sender=user,
                    )
                messages.success(request, "Development updated successfully.")
            else:
                created_task = Task.objects.create(
                    user_id=owner.id if user.role in ["politician", "politician_staff"] else user.id,
                    type="development",
                    priority=request.POST.get("priority"),
                    title=request.POST.get("title"),
                    description=request.POST.get("description"),
                    progress=request.POST.get("progress") or 0,
                    region_id=request.POST.get("region"),
                    officer_incharge_id=request.POST.get("officer_incharge") or owner.id,
                    status=request.POST.get("status") == "1",
                    start_date=request.POST.get("start_date") or dt.now().date(),
                    delivery_date=request.POST.get("delivery_date") or None,
                )
                docs = request.FILES.getlist("document")
                if docs:
                    created_task.document = docs[0]
                    created_task.save()
                    if len(docs) > 1:
                        for doc in docs[1:]:
                            task_attachments.objects.create(task=created_task, document=doc)
                notify_task_submission(created_task, created_task.type, created_task.type)
                messages.success(request, "Development created successfully.")

            if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                return JsonResponse({"status": "success", "message": "Development updated successfully." if agenda_id else "Development created successfully."})
            return redirect("development_management")
        except Exception as e:
            if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                return JsonResponse({"status": "error", "message": str(e)}, status=500)
            messages.error(request, f"An error occurred: {str(e)}")
            return redirect("development_management")


@method_decorator([session_required,admin_or_politician_required], name='dispatch')     
class AgendaDeleteView(View):
    def post(self, request, id):
        user = User.objects.get(id=request.session['user_id'])
        qs = Task.objects.filter(id=id, type__in=["agenda", "development"])
        if user.role in ["politician", "politician_staff"]:
            qs = qs.filter(officer_incharge=effective_politician_for(user))
        task_type = "agenda"
        if qs.exists():
            task_type = qs.first().type
            qs.delete()
        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return JsonResponse({"status": "success", "message": "Agenda archived successfully." if task_type == "agenda" else "Development archived successfully."})
        if task_type == "development":
            return redirect("development_management")
        return redirect("agenda_management")


@method_decorator([session_required], name='dispatch')     
class SaveLetterViewset(View):

    def post(self, request, *args, **kwargs):
        try:
            User.objects.get(id=request.session['user_id'])
            data = json.loads(request.body)
            file_name = data.get("file_name", "letter")
            content = data.get("content")

            path = f"media/letters/{file_name}.html"
            os.makedirs("media/letters", exist_ok=True)

            with open(path, "w", encoding="utf-8") as f:
                f.write(content)

            return JsonResponse({"status": "saved"})    
        except:
            return redirect('/login/')
# views.py

@method_decorator([session_required], name='dispatch')
class UpdateProfileView(View):
    def post(self, request):
        try:
            user = User.objects.get(id=request.session['user_id'])

            # --- Personal ---
            if "full_name" in request.POST:
                full_name = request.POST.get("full_name", "").strip()
                parts = full_name.split(" ", 1)
                user.first_name = parts[0]
                user.last_name = parts[1] if len(parts) > 1 else ""
            
            if "email" in request.POST:
                user.email = request.POST.get("email")
            if "contact_no" in request.POST:
                user.contact_no = request.POST.get("contact_no")
            if "dob" in request.POST:
                user.dob = request.POST.get("dob") or None
            if "gender" in request.POST:
                user.gender = request.POST.get("gender") or ""
            if "marital_status" in request.POST:
                user.marital_status = request.POST.get("marital_status") or ""
            if "aadhaar_no" in request.POST:
                user.aadhaar = request.POST.get("aadhaar_no")

            # --- Address ---
            if "perm_address" in request.POST:
                user.address = request.POST.get("perm_address")
            if "perm_district" in request.POST:
                user.district = request.POST.get("perm_district")
            if "perm_state" in request.POST:
                user.state = request.POST.get("perm_state")
            if "perm_pin_code" in request.POST:
                user.pin_code = request.POST.get("perm_pin_code")
            if "perm_parliamentary_constituency" in request.POST:
                user.parliamentary_constituency = request.POST.get("perm_parliamentary_constituency")
            if "perm_assembly_constituency" in request.POST:
                user.assembly_constituency = request.POST.get("perm_assembly_constituency")
            if "temp_parliamentary_constituency" in request.POST:
                user.temp_parliamentary_constituency = request.POST.get("temp_parliamentary_constituency")
            if "temp_assembly_constituency" in request.POST:
                user.temp_assembly_constituency = request.POST.get("temp_assembly_constituency")
            if "temp_address" in request.POST:
                user.temp_address = request.POST.get("temp_address")
            if "temp_district" in request.POST:
                user.temp_district = request.POST.get("temp_district")
            if "temp_state" in request.POST:
                user.temp_state = request.POST.get("temp_state")
            if "temp_pin_code" in request.POST:
                user.temp_pin_code = request.POST.get("temp_pin_code")

            # --- Professional ---
            if "education" in request.POST:
                user.education = request.POST.get("education")
            if "designation" in request.POST:
                user.designation = request.POST.get("designation") or ""
            
            user.lang_hindi = bool(request.POST.get("lang_hindi"))
            user.lang_english = bool(request.POST.get("lang_english"))
            user.lang_other = bool(request.POST.get("lang_other"))
            
            if "profession" in request.POST:
                user.profession = request.POST.getlist("profession")  # list

            # --- Social ---
            if "social_instagram" in request.POST:
                user.social_instagram = request.POST.get("social_instagram")
            if "social_x" in request.POST:
                user.social_x = request.POST.get("social_x")
            if "social_facebook" in request.POST:
                user.social_facebook = request.POST.get("social_facebook")
            if "social_linkedin" in request.POST:
                user.social_linkedin = request.POST.get("social_linkedin")
            
            # --- Political & Professional Association ---
            has_assoc = request.POST.get("has_association") == "on"

            if has_assoc:
                # Political
                user.party_name = request.POST.get("party_name", "")
                user.party_designation = request.POST.get("party_designation", "")
                if user.party_designation:
                    user.designation = user.party_designation
                
                # Professional
                user.professional_domain = request.POST.get("professional_domain", "")
                user.professional_designation = request.POST.get("professional_designation", "")
                user.is_professional = True
            else:
                user.party_name = ""
                user.party_designation = ""
                user.designation = ""
                user.professional_domain = ""
                user.professional_designation = ""
                user.is_professional = False
            
            # --- Photo ---
            if request.FILES.get("profile_photo"):
                user.profile_photo = request.FILES["profile_photo"]

            if request.FILES.get("cover_photo"):
                user.cover_photo = request.FILES.get("cover_photo")

            user.save()

            # --- Rebuild session ---
            u = user  # shorthand
            request.session["user"] = {
                "first_name": u.first_name,
                "last_name": u.last_name,
                "email": u.email,
                "contact_no": u.contact_no,
                "gender": u.gender or "",
                "dob": str(u.dob) if u.dob else "",
                "marital_status": u.marital_status,
                "aadhaar_no": u.aadhaar or "",
                "address": u.address or "",
                "district": u.district or "",
                "state": u.state or "",
                "pin_code": u.pin_code or "",
                "parliamentary_constituency": u.parliamentary_constituency or "",
                "assembly_constituency": u.assembly_constituency or "",
                "temp_parliamentary_constituency": u.temp_parliamentary_constituency or "",
                "temp_assembly_constituency": u.temp_assembly_constituency or "",
                "temp_address": u.temp_address or "",
                "temp_district": u.temp_district or "",
                "temp_state": u.temp_state or "",
                "temp_pin_code": u.temp_pin_code or "",
                "education": u.education or "",
                "designation": u.designation or "",
                "party_name": u.party_name or "",
                "party_designation": u.party_designation or "",
                "is_politician": u.role == 'politician' or bool(u.party_name),
                "is_professional": u.is_professional,
                "professional_domain": u.professional_domain or "",
                "professional_designation": u.professional_designation or "",
                "marital_status": u.marital_status or "",
                "lang_hindi": u.lang_hindi,
                "lang_english": u.lang_english,
                "lang_other": u.lang_other,
                "profession": u.profession or [],
                "social_instagram": u.social_instagram or "",
                "social_x": u.social_x or "",
                "social_facebook": u.social_facebook or "",
                "social_linkedin": u.social_linkedin or "",
                "appointment_count": Appointment.objects.filter(user=u,status="approved").count(),
                "complaints_count": Task.objects.filter(user=u,type="complaint").count(),
                "suggestions_count": Task.objects.filter(user=u,type="suggestion").count(),
            }
            if u.profile_photo:
                request.session["profile_photo"] = u.profile_photo.url

            # --- Profile completion % ---
            fields = [
                u.first_name, u.email, u.contact_no, u.dob,
                u.marital_status, u.aadhaar,
                u.address, u.district, u.state, u.pin_code,
                u.education, u.designation,
                u.lang_hindi or u.lang_english or u.lang_other,
                u.profession,
                u.social_instagram or u.social_x or u.social_facebook or u.social_linkedin,
                u.profile_photo,
            ]
            filled = sum(1 for f in fields if f)
            request.session["profile_completion"] = round((filled / len(fields)) * 100)

        except Exception as e:
            import traceback
            traceback.print_exc()
            print("Profile update error:", e)
            # Do not redirect to login, as it seems like a logout to the user
            return redirect(request.META.get('HTTP_REFERER', '/'))

        return redirect(request.META.get('HTTP_REFERER', '/'))
    
@method_decorator([session_required,admin_or_politician_required], name='dispatch') 
class ComplaintManagementView(View):
    template_name = "web-admin/complaint_management.html"

    def get(self, request):
        try:
            user = User.objects.get(id=request.session['user_id'])
            owner = effective_politician_for(user)

            complaints = Task.objects.filter(type='complaint')
            if user.role in ["politician", "politician_staff"]:
                complaints = complaints.filter(Q(officer_incharge=owner) | Q(officer_incharge__politician=owner))

            complaints = complaints.select_related(
                'region', 'officer_incharge', 'user'
            ).prefetch_related(
                'replies','attachment_img'
            ).order_by('-id')

            regions = Region.objects.all()
            users = politician_team_queryset(owner) if user.role in ["politician", "politician_staff"] else User.objects.all()

            total_count = complaints.count()
            pending_count = complaints.filter(status=True).count()
            completed_count = complaints.filter(status=False).count()
            high_priority_count = complaints.filter(status=True, priority="high").count()

            return render(request, self.template_name, {
                "complaints": complaints,
                "regions": regions,
                "users": users,
                "total_count": total_count,
                "pending_count": pending_count,
                "completed_count": completed_count,
                "high_priority_count": high_priority_count,
            })

        except Exception as e:
            import traceback
            traceback.print_exc()
            print("Error in ComplaintManagementView GET:", e)
            return redirect('/login/')


    def post(self, request):
        try:
            user = User.objects.get(id=request.session['user_id'])
            owner = effective_politician_for(user)
            task_id = request.POST.get("task_id")
            if task_id:
                task = get_object_or_404(Task, id=task_id, type="complaint")

                if user.role in ["politician", "politician_staff"]:
                    if task.officer_incharge_id != owner.id and task.officer_incharge.politician_id != owner.id:
                        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                            return JsonResponse({"status": "error", "message": "You do not have permission to update this complaint."}, status=403)
                        messages.error(request, "You do not have permission to update this complaint.")
                        return redirect("complaint_management")

                    reply_description = request.POST.get("reply_description", "").strip()
                    reply_document = request.FILES.get("reply_document")
                    is_first_reply = not task.replies.exists()

                    if is_first_reply and (not reply_description or not reply_document):
                        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                            return JsonResponse({"status": "error", "message": "First reply requires both description and attachment."}, status=400)
                        messages.error(request, "First reply requires both description and attachment.")
                        return redirect("complaint_management")

                    if (not is_first_reply) and (not reply_description and not reply_document):
                        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                            return JsonResponse({"status": "error", "message": "Add a description or attachment to send a reply."}, status=400)
                        messages.error(request, "Add a description or attachment to send a reply.")
                        return redirect("complaint_management")

                    task.priority = request.POST.get("priority") or task.priority
                    if request.POST.get("delivery_date"):
                        task.delivery_date = request.POST.get("delivery_date")
                    if request.POST.get("officer_incharge"):
                        task.officer_incharge_id = request.POST.get("officer_incharge")
                    
                    new_progress = request.POST.get("progress")
                    if new_progress is not None:
                        task.progress = int(new_progress)
                    if "status" in request.POST:
                        task.status = request.POST.get("status") == "1"
                    else:
                        if task.progress == 100:
                            task.status = False

                    task.is_reviewed = True
                    task.update_by = user
                    task.save()

                    if reply_description or reply_document:
                        SuggestionReply.objects.create(
                            task=task,
                            description=reply_description or "",
                            document=reply_document,
                            progress=task.progress,
                            update_by=user
                        )

                    if not task.status:
                        notify_task_update(
                            task,
                            "complaint",
                            "Complaint closed",
                            f"Complaint '{task.title}' received a reply and is marked closed.",
                            sender=user,
                        )
                    else:
                        notify_task_update(
                            task,
                            "complaint",
                            "Complaint progress updated",
                            f"Complaint '{task.title}' received a new progress update.",
                            sender=user,
                        )
                    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                        return JsonResponse({"status": "success", "message": "Complaint updated successfully."})
                    messages.success(request, "Complaint updated successfully.")
                    return redirect("complaint_management")

                if task.is_reviewed:
                    reply_description = request.POST.get("reply_description") or request.POST.get("description")
                    officer_id = request.POST.get("officer_incharge") or task.officer_incharge_id
                    task.officer_incharge = User.objects.get(id=officer_id)
                    new_progress = request.POST.get("progress")
                    if new_progress is not None:
                        task.progress = int(new_progress)
                    if "status" in request.POST:
                        task.status = request.POST.get("status") == "1"
                    task.save()

                    if reply_description or request.FILES.get("document"):
                        SuggestionReply.objects.create(
                            task=task,
                            description=reply_description or "",
                            document=request.FILES.get("document"),
                            progress=task.progress,
                            update_by=user
                        )
                    notify_task_update(
                        task,
                        "complaint",
                        "Complaint updated",
                        f"Complaint '{task.title}' received a new reply.",
                        sender=user,
                    )
                else:
                    task.title = request.POST.get("title") or task.title
                    task.description = request.POST.get("description") or task.description
                    task.priority = request.POST.get("priority") or task.priority
                    task.progress = request.POST.get("progress") or task.progress
                    task.region_id = request.POST.get("region") or task.region_id
                    task.officer_incharge_id = request.POST.get("officer_incharge") or task.officer_incharge_id

                    if request.POST.get("start_date"):
                        task.start_date = request.POST.get("start_date")

                    if request.POST.get("delivery_date"):
                        task.delivery_date = request.POST.get("delivery_date")

                    if request.FILES.get("document"):
                        task.document = request.FILES.get("document")
                    if "status" in request.POST:
                        task.status = request.POST.get("status") == "1"
                    task.is_reviewed = True
                    task.update_by = user

                    task.save()
                    notify_task_update(
                        task,
                        "complaint",
                        "Complaint submitted for action",
                        f"Complaint '{task.title}' is now assigned and under review.",
                        sender=user,
                    )
                if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                    return JsonResponse({"status": "success", "message": "Complaint updated successfully"})
                messages.success(request, "Complaint updated successfully")
                return redirect("complaint_management")
            else:
                officer_incharge_id = request.POST.get("officer_incharge") or owner.id
                status_val = request.POST.get("status") == "1" if "status" in request.POST else True
                task = Task.objects.create(
                    user_id=owner.id if user.role in ["politician", "politician_staff"] else user.id,
                    type="complaint",
                    title=request.POST.get("title"),
                    description=request.POST.get("description"),
                    priority=request.POST.get("priority") or None,
                    progress=request.POST.get("progress") or 0,
                    region_id=request.POST.get("region"),
                    officer_incharge_id=officer_incharge_id,
                    start_date=request.POST.get("start_date") or dt.now().date(),
                    delivery_date=request.POST.get("delivery_date") or None,
                    document=request.FILES.get("document"),
                    status=status_val,
                )
                for img in request.FILES.getlist("images"):
                    task_attachments.objects.create(task=task, document=img)
                notify_task_submission(task, "complaint", "complaint")
                if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                    return JsonResponse({"status": "success", "message": "Complaint created successfully"})
                messages.success(request, "Complaint created successfully")
                return redirect("complaint_management")

        except Exception as e:
            import traceback
            traceback.print_exc()
            print("Error in ComplaintManagementView POST:", e)
            if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                return JsonResponse({"status": "error", "message": str(e)}, status=500)
            return redirect('/login/')


@method_decorator([session_required,admin_or_politician_required], name='dispatch') 
class ComplaintDeleteView(View):
    def post(self, request, pk):
        user = User.objects.get(id=request.session['user_id'])
        qs = Task.objects.filter(id=pk, type="complaint")
        if user.role in ["politician", "politician_staff"]:
            qs = qs.filter(officer_incharge=effective_politician_for(user))
        if qs.exists():
            qs.delete()
        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return JsonResponse({"status": "success", "message": "Grievance archived successfully."})
        return redirect("complaint_management")
    
class GetPoliticalPartyView(APIView):
     def get(self, request):
        try:
            parties = political_party.objects.all().order_by('-id')
            serializer = PoliticalPartySerializer(parties, many=True)
            return Response({"status": True,"parties": serializer.data})
        except Exception as e:
            return Response({"status": False,"message": str(e)})


@method_decorator([session_required, admin_required], name='dispatch')
class MasterDataManagementView(View):
    template_name = "web-admin/master_data_management.html"

    def get(self, request):
        states = State.objects.annotate(
            constituency_count=Count('constituencies', distinct=True),
            mla_count=Count('constituencies', filter=Q(constituencies__type='MLA'), distinct=True),
            ls_count=Count('constituencies', filter=Q(constituencies__type='LS'), distinct=True),
        ).order_by('name')
        return render(request, self.template_name, {
            "states": states,
            "constituencies": Constituency.objects.select_related('state').all().order_by('-id'),
            "districts": District.objects.select_related('state').all().order_by('name'),
            "ministries": Ministry.objects.all().order_by('-id'),
        })

    def post(self, request):
        model_type = request.POST.get("model_type")
        record_id = request.POST.get("record_id")
        name = camelcase(request.POST.get("name") or "").strip()

        if not name:
            messages.error(request, "Name is required.")
            return redirect("master_data_management")

        if model_type == "state":
            if record_id:
                State.objects.filter(id=record_id).update(name=name)
                messages.success(request, "State updated successfully.")
            else:
                State.objects.create(name=name)
                messages.success(request, "State created successfully.")
        elif model_type == "constituency":
            state_id = request.POST.get("state_id")
            type = request.POST.get("type")
            if not state_id:
                messages.error(request, "State is required for constituency.")
                return redirect("master_data_management")

            if record_id:
                Constituency.objects.filter(id=record_id).update(name=name, state_id=state_id, type=type)
                messages.success(request, "Constituency updated successfully.")
            else:
                Constituency.objects.create(name=name, state_id=state_id, type=type)
                messages.success(request, "Constituency created successfully.")
                
        elif model_type == "district":
            state_id = request.POST.get("state_id")
            if not state_id:
                messages.error(request, "State is required for district.")
                return redirect("master_data_management")

            if record_id:
                District.objects.filter(id=record_id).update(name=name, state_id=state_id)
                messages.success(request, "District updated successfully.")
            else:
                District.objects.create(name=name, state_id=state_id)
                messages.success(request, "District created successfully.")
        elif model_type == "ministry":
            rank = request.POST.get("rank")
            if record_id:
                Ministry.objects.filter(id=record_id).update(name=name, rank=rank)
                messages.success(request, "Ministry updated successfully.")
            else:
                Ministry.objects.create(name=name, rank=rank)
                messages.success(request, "Ministry created successfully.")

        return redirect("master_data_management")


@method_decorator([session_required, admin_required], name='dispatch')
class StateDeleteView(View):
    def post(self, request, pk):
        State.objects.filter(id=pk).delete()
        messages.success(request, "State deleted successfully.")
        return redirect("master_data_management")


@method_decorator([session_required, admin_required], name='dispatch')
class ConstituencyDeleteView(View):
    def post(self, request, pk):
        Constituency.objects.filter(id=pk).delete()
        messages.success(request, "Constituency deleted successfully.")
        return redirect("master_data_management")


@method_decorator([session_required, admin_required], name='dispatch')
class MinistryDeleteView(View):
    def post(self, request, pk):
        Ministry.objects.filter(id=pk).delete()
        messages.success(request, "Ministry deleted successfully.")
        return redirect("master_data_management")


@method_decorator([session_required, admin_required], name='dispatch')
class DistrictDeleteView(View):
    def post(self, request, pk):
        district = District.objects.filter(id=pk).first()
        state_id = district.state_id if district else None
        District.objects.filter(id=pk).delete()
        messages.success(request, "District deleted successfully.")
        if state_id:
            return redirect("state_districts", state_id=state_id)
        return redirect("master_data_management")


@method_decorator([session_required, admin_required], name='dispatch')
class StateConstituenciesView(View):
    """Dedicated page: shows all constituencies for a given state."""
    template_name = "web-admin/state_constituencies.html"

    def get(self, request, state_id):
        state = State.objects.filter(id=state_id).first()
        if not state:
            messages.error(request, "State not found.")
            return redirect("master_data_management")

        type_filter = (request.GET.get("type") or "").upper()
        type_labels = {
            "MLA": "Assembly Constituencies",
            "LS": "Parliament Constituencies",
            "RS": "Rajya Sabha Constituencies",
            "MLC": "MLC Constituencies",
        }
        if type_filter in type_labels:
            constituencies = Constituency.objects.filter(state=state, type=type_filter).order_by('name')
            type_label = type_labels[type_filter]
        else:
            constituencies = Constituency.objects.filter(state=state).order_by('name')
            type_filter = ""
            type_label = "All Constituencies"

        states = State.objects.all().order_by('name')
        return render(request, self.template_name, {
            "state": state,
            "constituencies": constituencies,
            "states": states,
            "type_filter": type_filter,
            "type_label": type_label,
        })

    def post(self, request, state_id):
        state = State.objects.filter(id=state_id).first()
        if not state:
            messages.error(request, "State not found.")
            return redirect("master_data_management")
        model_type = request.POST.get("model_type")
        record_id = request.POST.get("record_id")
        name = camelcase(request.POST.get("name") or "").strip()

        if not name:
            messages.error(request, "Name is required.")
            return redirect("state_constituencies", state_id=state_id)

        current_type = request.POST.get("current_type", "")
        if model_type == "constituency":
            constituency_type = request.POST.get("type")
            if record_id:
                Constituency.objects.filter(id=record_id).update(name=name, state_id=request.POST.get("state_id"), type=constituency_type)
                messages.success(request, "Constituency updated successfully.")
            else:
                Constituency.objects.create(name=name, state=state, type=constituency_type)
                messages.success(request, "Constituency created successfully.")

        redirect_url = reverse("state_constituencies", kwargs={"state_id": state_id})
        if current_type:
            redirect_url = f"{redirect_url}?type={current_type}"
        return redirect(redirect_url)


@method_decorator([session_required, admin_required], name='dispatch')
class StateDistrictsView(View):
    """Dedicated page: shows all districts for a given state."""
    template_name = "web-admin/state_districts.html"

    def get(self, request, state_id):
        state = State.objects.filter(id=state_id).first()
        if not state:
            messages.error(request, "State not found.")
            return redirect("master_data_management")
        districts = District.objects.filter(state=state).order_by('name')
        states = State.objects.all().order_by('name')  # for modal dropdown
        return render(request, self.template_name, {
            "state": state,
            "districts": districts,
            "states": states,
        })

    def post(self, request, state_id):
        """Create or update a district from the state districts page."""
        state = State.objects.filter(id=state_id).first()
        if not state:
            return redirect("master_data_management")

        model_type = request.POST.get("model_type")
        record_id  = request.POST.get("record_id")
        name = (request.POST.get("name") or "").strip().title()

        if not name:
            messages.error(request, "Name is required.")
            return redirect("state_districts", state_id=state_id)

        if model_type == "district":
            if record_id:
                District.objects.filter(id=record_id).update(name=name, state_id=state_id)
                messages.success(request, "District updated successfully.")
            else:
                District.objects.create(name=name, state_id=state_id)
                messages.success(request, "District created successfully.")

        return redirect("state_districts", state_id=state_id)


class GetStateView(APIView):
    def get(self, request):
        try:
            states = State.objects.all().order_by('-id')
            serializer = StateSerializer(states, many=True)
            return Response({"status": True, "states": serializer.data})
        except Exception as e:
            return Response({"status": False, "message": str(e)})

class GetMinistryView(APIView):
    def get(self, request):
        try:
            rank = request.GET.get("rank")
            ministries = Ministry.objects.all().order_by('-id')
            if rank:
                ministries = ministries.objects.filter(rank=rank).order_by('-id')
            serializer = MinistrySerializer(ministries, many=True)
            return Response({"status": True, "ministries": serializer.data})
        except Exception as e:
            return Response({"status": False, "message": str(e)})

class GetConstituencyView(APIView):
    def get(self, request):
        try:
            constituencies = Constituency.objects.select_related('state').all().order_by('-id')
            state_id = request.GET.get("state_id")
            state_name = request.GET.get("state_name")
            if state_id:
                constituencies = constituencies.filter(state_id=state_id)
            elif state_name:
                constituencies = constituencies.filter(state__name__iexact=state_name.strip())
            if request.GET.get("type"):
                constituencies = constituencies.filter(type=request.GET.get("type"))    
            serializer = ConstituencySerializer(constituencies, many=True)
            return Response({"status": True, "constituencies": serializer.data})
        except Exception as e:
            return Response({"status": False, "message": str(e)})
        
class GetDistrictView(APIView):
    def get(self, request):
        try:
            districts = District.objects.select_related('state').all().order_by('-id')
            state_id = request.GET.get("state_id")
            state_name = request.GET.get("state_name")
            if state_id:
                districts = districts.filter(state_id=state_id)
            elif state_name:
                districts = districts.filter(state__name__iexact=state_name.strip())
            serializer = DistrictSerializer(districts, many=True)
            return Response({"status": True, "districts": serializer.data})
        except Exception as e:
            return Response({"status": False, "message": str(e)})

@method_decorator([session_required,admin_required], name='dispatch') 
class PoliticalPartyView(View):
    template_name = "web-admin/political_party.html"

    def get(self, request):
        try:
            user = User.objects.get(id=request.session['user_id'])
            parties = political_party.objects.all().order_by('-id')
            return render(request, self.template_name, {"parties": parties})
        except:
            return redirect('/login/')

    def post(self, request):
        try:
            user = User.objects.get(id=request.session['user_id'])
            party_id = request.POST.get("party_id")

            data = {
                "name": request.POST.get("name"),
                "abbreviation": request.POST.get("abbreviation"),
                "headquarters": request.POST.get("headquarters"),
            }

            if request.POST.get("founded_date"):
                data["founded_date"] = request.POST.get("founded_date")

            icon = request.FILES.get("party_icon")

            if party_id:
                obj = political_party.objects.get(id=party_id)

                obj.name = data["name"]
                obj.abbreviation = data["abbreviation"]
                obj.headquarters = data["headquarters"]
                obj.founded_date = data.get("founded_date")

                if icon:  # only update if new uploaded
                    obj.party_icon = icon

                obj.save()

            else:
                political_party.objects.create(
                    **data,
                    party_icon=icon
                )

            return redirect("party_management")

        except Exception as e:
            print("ERROR:", e)
            return redirect('/login/')


@method_decorator([session_required,admin_required], name='dispatch') 
class PoliticalPartyDeleteView(View):
    def get(self, request, pk):
        political_party.objects.filter(id=pk).delete()
        return redirect("party_management")
   
   
@method_decorator([session_required, admin_or_politician_required],name='dispatch')
class MyProfileViewset(View):

    template_name = 'web-admin/my_profile.html'

    def get(self, request):

        if not request.session.get('user_id'):
            return redirect('/login/')

        user = User.objects.get(
            id=request.session['user_id']
        )

        elections = election_history.objects.filter(user=user)
        education = Education_background.objects.filter(user=user)

        permanent_address = UserAddress.objects.filter(
            user=user,
            address_type='permanent'
        ).first()

        temporary_address = UserAddress.objects.filter(
            user=user,
            address_type='temporary'
        ).first()

        ministry_portfolio = UserMinistryPortfolio.objects.filter(
            user=user
        ).first()

        extra_mobiles = UserMobile.objects.filter(
            user=user,
            is_primary=False
        )

        landlines = UserLandline.objects.filter(
            user=user
        )
        extra_emails = UserEmail.objects.filter(
            user=user,
            is_primary=False
        )
        personal_secretary = UserPersonalSecretary.objects.filter(user=user).first()
        positions_held = PositionHeld.objects.filter(user=user).order_by('id')

        context = {
            "personal_secretary": personal_secretary,
            "user": user,
            "parties": political_party.objects.all(),

            "elections": elections,
            "education": education,

            "permanent_address": permanent_address,
            "temporary_address": temporary_address,
            "address": permanent_address,

            "extra_mobiles": extra_mobiles,
            "landlines": landlines,
            "extra_emails": extra_emails,

            "ministry_portfolio": ministry_portfolio,
            "positions_held": positions_held,
        }

        return render(
            request,
            self.template_name,
            context
        )

    def post(self, request):
        errors = []
        updated_user_fields = []

        try:
            user = User.objects.get(id=request.session['user_id'])
        except User.DoesNotExist:
            return JsonResponse({"status": "error", "message": "User not found."}, status=404)

        def try_save_user_field(field_name, value):
            try:
                setattr(user, field_name, value)
                updated_user_fields.append(field_name)
            except Exception as e:
                errors.append(f"{field_name}: {str(e)}")
        if 'first_name' in request.POST:
            try_save_user_field('first_name', request.POST.get('first_name', ''))

        if 'last_name' in request.POST:
            try_save_user_field('last_name', request.POST.get('last_name', ''))

        if 'email' in request.POST:
            try_save_user_field('email', request.POST.get('email', ''))

        if 'dob' in request.POST:
            try_save_user_field('dob', request.POST.get('dob') or None)

        if 'designation' in request.POST:
            try_save_user_field('designation', request.POST.get('designation', ''))

        if 'position' in request.POST:
            try_save_user_field('position', request.POST.get('position', ''))

        if 'party_name' in request.POST:
            try_save_user_field('party_name', request.POST.get('party_name', ''))

        if 'party_designation' in request.POST:
            try_save_user_field('party_designation', request.POST.get('party_designation', ''))

        if 'marital_status' in request.POST:
            marital_status = request.POST.get('marital_status', 'unmarried')
            try_save_user_field('marital_status', marital_status)

            if marital_status == 'married':
                if 'date_of_marriage' in request.POST:
                    try_save_user_field('date_of_marriage', request.POST.get('date_of_marriage') or None)
                if 'spouse_name' in request.POST:
                    try_save_user_field('spouse_name', request.POST.get('spouse_name', ''))
                if 'sons_count' in request.POST:
                    try:
                        try_save_user_field('sons_count', int(request.POST.get('sons_count', 0) or 0))
                    except ValueError:
                        errors.append("sons_count: invalid integer")
                if 'daughters_count' in request.POST:
                    try:
                        try_save_user_field('daughters_count', int(request.POST.get('daughters_count', 0) or 0))
                    except ValueError:
                        errors.append("daughters_count: invalid integer")
            else:
                # Clear marital fields if unmarried
                try_save_user_field('date_of_marriage', None)
                try_save_user_field('spouse_name', '')
                try_save_user_field('sons_count', 0)
                try_save_user_field('daughters_count', 0)

        if 'father_name' in request.POST:
            try_save_user_field('father_name', request.POST.get('father_name', ''))

        if 'mother_name' in request.POST:
            try_save_user_field('mother_name', request.POST.get('mother_name', ''))

        if 'place_of_birth' in request.POST:
            try_save_user_field('place_of_birth', request.POST.get('place_of_birth', ''))

        if 'education' in request.POST:
            try_save_user_field('education', request.POST.get('education', ''))

        if 'profession' in request.POST:
            try_save_user_field('profession', request.POST.getlist('profession'))

        if 'aadhar_number' in request.POST:
            try_save_user_field('aadhaar', request.POST.get('aadhar_number', ''))

        if 'special_interests' in request.POST:
            try_save_user_field('special_interests', request.POST.get('special_interests', ''))

        if 'countries_visited' in request.POST:
            try_save_user_field('countries_visited', request.POST.get('countries_visited', ''))

        if 'hobbies' in request.POST:
            try_save_user_field('hobbies', request.POST.get('hobbies', ''))

        if 'sports_clubs' in request.POST:
            try_save_user_field('sports_clubs', request.POST.get('sports_clubs', ''))

        if 'social_instagram' in request.POST:
            try_save_user_field('social_instagram', request.POST.get('social_instagram', '') or None)

        if 'social_x' in request.POST:
            try_save_user_field('social_x', request.POST.get('social_x', '') or None)

        if 'social_facebook' in request.POST:
            try_save_user_field('social_facebook', request.POST.get('social_facebook', '') or None)

        if 'social_linkedin' in request.POST:
            try_save_user_field('social_linkedin', request.POST.get('social_linkedin', '') or None)

        if request.FILES.get('profile_photo'):
            try:
                user.profile_photo = request.FILES['profile_photo']
                updated_user_fields.append('profile_photo')
            except Exception as e:
                errors.append(f"profile_photo: {str(e)}")

        if request.FILES.get('cover_photo'):
            try:
                user.cover_photo = request.FILES['cover_photo']
                updated_user_fields.append('cover_photo')
            except Exception as e:
                errors.append(f"cover_photo: {str(e)}")

        if updated_user_fields:
            try:
                user.save(update_fields=updated_user_fields)
                # Refresh session name if first_name or last_name changed
                if 'first_name' in updated_user_fields or 'last_name' in updated_user_fields:
                    full_name = f"{user.first_name} {user.last_name}".strip()
                    request.session['name'] = full_name
                    request.session.modified = True
            except Exception as e:
                errors.append(f"user_save: {str(e)}")

        perm_fields = ['perm_street', 'perm_city', 'perm_state', 'perm_postal_code']
        if any(f in request.POST for f in perm_fields):
            try:
                permanent_address, _ = UserAddress.objects.get_or_create(
                    user=user, address_type='permanent'
                )
                if 'perm_street' in request.POST:
                    permanent_address.street = request.POST.get('perm_street', '')
                if 'perm_city' in request.POST:
                    permanent_address.city = request.POST.get('perm_city', '')
                if 'perm_state' in request.POST:
                    permanent_address.state = request.POST.get('perm_state', '')
                if 'perm_postal_code' in request.POST:
                    permanent_address.postal_code = request.POST.get('perm_postal_code', '')
                permanent_address.country = 'India'
                permanent_address.save()
            except Exception as e:
                errors.append(f"permanent_address: {str(e)}")

 
        temp_fields = ['temp_street', 'temp_city', 'temp_state', 'temp_postal_code']
        if any(f in request.POST for f in temp_fields):
            try:
                temporary_address, _ = UserAddress.objects.get_or_create(
                    user=user, address_type='temporary'
                )
                if 'temp_street' in request.POST:
                    temporary_address.street = request.POST.get('temp_street', '')
                if 'temp_city' in request.POST:
                    temporary_address.city = request.POST.get('temp_city', '')
                if 'temp_state' in request.POST:
                    temporary_address.state = request.POST.get('temp_state', '')
                if 'temp_postal_code' in request.POST:
                    temporary_address.postal_code = request.POST.get('temp_postal_code', '')
                temporary_address.country = 'India'
                temporary_address.save()
            except Exception as e:
                errors.append(f"temporary_address: {str(e)}")

        if 'mobile_numbers[]' in request.POST:
            try:
                mobile_numbers = [
                    m.strip()
                    for m in request.POST.getlist('mobile_numbers[]')
                    if m.strip()
                ]
                if mobile_numbers:
                    try:
                        user.contact_no = mobile_numbers[0]
                        user.save(update_fields=['contact_no'])
                    except Exception as e:
                        errors.append(f"primary_mobile: {str(e)}")

                try:
                    UserMobile.objects.filter(user=user, is_primary=False).delete()
                    for mobile in mobile_numbers[1:]:
                        UserMobile.objects.create(
                            user=user,
                            mobile_number=mobile,
                            is_primary=False
                        )
                except Exception as e:
                    errors.append(f"extra_mobiles: {str(e)}")

            except Exception as e:
                errors.append(f"mobile_numbers: {str(e)}")

        if 'landline_numbers[]' in request.POST:
            try:
                UserLandline.objects.filter(user=user).delete()
                for landline in request.POST.getlist('landline_numbers[]'):
                    if landline.strip():
                        try:
                            UserLandline.objects.create(
                                user=user,
                                landline_number=landline.strip()
                            )
                        except Exception as e:
                            errors.append(f"landline ({landline}): {str(e)}")
            except Exception as e:
                errors.append(f"landlines: {str(e)}")

        if 'pa_contact_numbers[]' in request.POST:
            try:
                pa_contacts = [
                    pa.strip()
                    for pa in request.POST.getlist('pa_contact_numbers[]')
                    if pa.strip()
                ]
                user.pa_contact_numbers_list = pa_contacts
                user.save(update_fields=['pa_contact_numbers_list'])
            except Exception as e:
                errors.append(f"pa_contact_numbers: {str(e)}")


        if 'emails[]' in request.POST:
            try:
                UserEmail.objects.filter(user=user, is_primary=False).delete()
                for em in request.POST.getlist('emails[]'):
                    if em.strip() and em.strip() != user.email:
                        try:
                            UserEmail.objects.create(
                                user=user,
                                email=em.strip(),
                                is_primary=False
                            )
                        except Exception as e:
                            errors.append(f"email ({em}): {str(e)}")
            except Exception as e:
                errors.append(f"emails: {str(e)}")


        if 'held_position' in request.POST:
            try:
                PositionHeld.objects.filter(user=user).delete()
                descs      = request.POST.getlist('held_position')
                date_froms = request.POST.getlist('position_from')
                date_tos   = request.POST.getlist('position_to')

                for i, desc in enumerate(descs):
                    if not desc.strip():
                        continue
                    try:
                        PositionHeld.objects.create(
                            user=user,
                            position=desc.strip(),
                            tenure=date_froms[i] if i < len(date_froms) and date_froms[i] else None,
                            position_to=date_tos[i]     if i < len(date_tos)   and date_tos[i]   else None,
                        )
                    except Exception as e:
                        errors.append(f"position_held[{i}]: {str(e)}")
            except Exception as e:
                errors.append(f"positions_held: {str(e)}")

        try:
            holds_ministry = request.POST.get('holds_ministry') == 'on'
            if holds_ministry:
                ministry_val = request.POST.get('ministerMinistry', '').strip()
                rank_val     = request.POST.get('ministerRank', '').strip()
                try:
                    portfolio, _ = UserMinistryPortfolio.objects.get_or_create(user=user)
                    if rank_val:
                        portfolio.rank = rank_val
                    if ministry_val:
                        portfolio.ministry_id = ministry_val
                    portfolio.save()
                except Exception as e:
                    errors.append(f"ministry_portfolio: {str(e)}")
                try:
                    user.ministry_id = ministry_val if ministry_val else None
                    user.save(update_fields=['ministry'])
                except Exception as e:
                    errors.append(f"user.ministry: {str(e)}")
            else:
                try:
                    UserMinistryPortfolio.objects.filter(user=user).delete()
                    user.ministry = None
                    user.save(update_fields=['ministry'])
                except Exception as e:
                    errors.append(f"ministry_clear: {str(e)}")
        except Exception as e:
            errors.append(f"holds_ministry: {str(e)}")

        ps_keys = ['ps_name', 'ps_mobile', 'ps_landline', 'ps_email']
        if any(k in request.POST for k in ps_keys):
            try:
                ps_name     = request.POST.get('ps_name', '').strip()
                ps_mobile   = request.POST.get('ps_mobile', '').strip()
                ps_landline = request.POST.get('ps_landline', '').strip()
                ps_email    = request.POST.get('ps_email', '').strip()

                if ps_name or ps_mobile or ps_landline or ps_email:
                    ps, _ = UserPersonalSecretary.objects.get_or_create(user=user)
                    if 'ps_name' in request.POST:
                        ps.name = ps_name
                    if 'ps_mobile' in request.POST:
                        ps.mobile_number = ps_mobile
                    if 'ps_landline' in request.POST:
                        ps.landline_number = ps_landline
                    if 'ps_email' in request.POST:
                        ps.email = ps_email or None
                    ps.save()
                else:
                    UserPersonalSecretary.objects.filter(user=user).delete()
            except Exception as e:
                errors.append(f"personal_secretary: {str(e)}")
        if errors:
            return JsonResponse({
                "status": "partial",
                "message": "Profile updated with some errors.",
                "errors": errors
            }, status=207)

        return JsonResponse({"status": "success", "message": "Profile updated successfully."})

@method_decorator([session_required, admin_or_politician_required], name='dispatch')
class MemberManagementView(View):
    template_name = "web-admin/member_management.html"

    POLITICIAN_ROLES = ['photographer', 'media_personnel', 'politician_staff']

    def get(self, request):
        current_user = User.objects.get(id=request.session['user_id'])
        if current_user.role == "politician":
            members = User.objects.filter(politician=current_user).order_by('-id')
            politicians = User.objects.filter(id=current_user.id, is_active=True)
        else:
            members = User.objects.all().order_by('-id')
            politicians = User.objects.filter(role='politician', is_active=True)
        return render(request, self.template_name, {
            "members": members,
            "politicians": politicians,
            "managed_modules": STAFF_MANAGED_MODULES,
            "current_user": current_user,
            "total_count": members.count(),
            "active_count": members.filter(is_active=True).count(),
            "inactive_count": members.filter(is_active=False).count(),
            "staff_count": members.filter(role__in=['admin', 'politician_staff']).count(),
        })

    def post(self, request):
        action = request.POST.get("action")
        current_user = User.objects.get(id=request.session['user_id'])
        is_politician_owner = current_user.role == "politician"

        # ADD MEMBER
        if action == "add":
            role = request.POST.get("role", "user")
            politician_id = request.POST.get("politician") or None
            if is_politician_owner:
                role = "politician_staff"
                politician_id = current_user.id

            User.objects.create(
                username=request.POST["username"],
                email=request.POST["email"],
                first_name=request.POST["first_name"],
                last_name=request.POST["last_name"],
                password=request.POST["password"],
                role=role,
                designation=request.POST.get("designation", ""),
                contact_no=request.POST.get("contact_no", ""),
                is_active=request.POST.get("is_active") == "on",
                aadhaar=request.POST.get("aadhar_number"),
                politician_id=politician_id if role in self.POLITICIAN_ROLES else None,
                module_permissions=request.POST.getlist("module_permissions") if role == "politician_staff" else [],
            )
            return JsonResponse({"success": True})

        # EDIT MEMBER
        elif action == "edit":
            obj = User.objects.get(id=request.POST["id"])
            if is_politician_owner and obj.politician_id != current_user.id:
                return JsonResponse({"success": False, "error": "Access denied"}, status=403)
            obj.username = request.POST["username"]
            obj.email = request.POST["email"]
            obj.first_name = request.POST["first_name"]
            obj.last_name = request.POST["last_name"]
            obj.role = "politician_staff" if is_politician_owner else request.POST["role"]
            obj.is_active = request.POST.get("is_active") == "on"
            obj.aadhaar = request.POST.get("aadhar_number", obj.aadhaar)
            obj.designation = request.POST.get("designation", obj.designation)
            obj.contact_no = request.POST.get("contact_no", obj.contact_no)
            obj.module_permissions = request.POST.getlist("module_permissions") if obj.role == "politician_staff" else []

            if request.POST.get("password"):
                obj.password = request.POST["password"]

            # Only set politician for roles that require it; clear it for others
            if obj.role in self.POLITICIAN_ROLES:
                politician_id = current_user.id if is_politician_owner else request.POST.get("politician") or None
                obj.politician_id = politician_id
            else:
                obj.politician_id = None

            obj.save()
            return JsonResponse({"success": True})

        # DELETE MEMBER
        elif action == "delete":
            qs = User.objects.filter(id=request.POST["id"])
            if is_politician_owner:
                qs = qs.filter(politician=current_user, role="politician_staff")
            qs.delete()
            return JsonResponse({"success": True})

        # TOGGLE STATUS
        elif action == "toggle_status":
            try:
                obj = User.objects.get(id=request.POST["id"])
                if is_politician_owner and obj.politician_id != current_user.id:
                    return JsonResponse({"success": False, "error": "Access denied"}, status=403)
                obj.is_active = not obj.is_active
                obj.save()
                return JsonResponse({"success": True, "is_active": obj.is_active})
            except User.DoesNotExist:
                return JsonResponse({"success": False, "error": "User not found"}, status=404)

        return JsonResponse({"success": False})

class WebsiteHomeViewset(View):
    template_name = "website/home.html" 

    def get(self, request, *args, **kwargs):
        user_id = request.session.get('user_id')
        if user_id:
            try:
                user = User.objects.get(id=user_id)
                if user.role in ['admin', 'politician']:
                    return redirect('/web-dashboard/')
            except User.DoesNotExist:
                pass

        try:
            user = User.objects.get(id=request.session['user_id'])
            following = UserFollow.objects.filter(
                follower=user
            ).values_list('following_id', flat=True)
            polls = Poll.objects.filter(
                Q(post__user_id__in=following) | Q(post__post_type='Public'),
                is_active=True
            ).select_related('post', 'post__user')\
             .prefetch_related('options')\
             .order_by('-id')
            posts = Post.objects.filter(
                Q(user_id__in=following) | Q(post_type='Public')
            ).exclude(id__in=polls.values_list('post__id')).select_related('user').prefetch_related('media_files').order_by('-created_at')
            # --- Profile completion % ---
            fields = [
                user.first_name, user.email, user.contact_no, user.dob,
                user.marital_statusers, user.aadhaar,
                user.address, user.district, user.state, user.pin_code,
                user.edusercation, user.designation,
                user.lang_hindi or user.lang_english or user.lang_other,
                user.profession,
                user.social_instagram or user.social_x or user.social_facebook or user.social_linkedin,
                user.profile_photo,
            ]
            filled = sum(1 for f in fields if f)
            request.session["profile_completion"] = round((filled / len(fields)) * 100)
        except:
            polls = Poll.objects.filter(
                post__post_type='Public',
                is_active=True
            ).select_related('post', 'post__user')\
             .prefetch_related('options')\
             .order_by('-id')
            posts = Post.objects.filter(post_type='Public'
            ).exclude(id__in=polls.values_list('post__id')).select_related('user').prefetch_related('media_files').order_by('-created_at')
        def get_date(obj):
                return obj.created_at if hasattr(obj, "created_at") else obj.post.created_at
        combined = sorted(
            chain(posts, polls),
            key=get_date,
            reverse=True
        )
        page = request.GET.get('page', 1)
        paginator = Paginator(combined, 6)

        try:
            feed = paginator.page(page)
        except:
            feed = paginator.page(1)
 
        user_id = request.session.get('user_id')
        if user_id:
            feed_post_ids = []
            for item in feed:
                if hasattr(item, 'content_type'):  
                    feed_post_ids.append(item.id)
                else:  
                    feed_post_ids.append(item.post.id)
            
            reactions = PostReaction.objects.filter(user_id=user_id, post_id__in=feed_post_ids).values_list('post_id', 'reaction')
            reaction_dict = dict(reactions)
            
            for item in feed:
                if hasattr(item, 'content_type'):
                    item.user_reaction = reaction_dict.get(item.id)
                else:
                    item.post.user_reaction = reaction_dict.get(item.post.id)

        # Get suggested politicians (exclude already followed ones)
        suggested_politicians_query = User.objects.filter(
            role='politician',
            is_active=True
        ).order_by('-created_at')
        
        # If user is logged in, exclude politicians they already follow
        followed_politicians = []
        if user_id:
            try:
                current_user = User.objects.get(id=user_id)
                following_ids = UserFollow.objects.filter(
                    follower=current_user
                ).values_list('following_id', flat=True)
                
                followed_politicians = User.objects.filter(id__in=following_ids)
                
                suggested_politicians = suggested_politicians_query.exclude(
                    id__in=following_ids
                )[:8]
            except:
                suggested_politicians = suggested_politicians_query[:8]
        else:
            suggested_politicians = suggested_politicians_query[:8]

        return render(request, self.template_name, {
            "feed": feed,
            "suggested_politicians": suggested_politicians,
            "followed_politicians": followed_politicians
        })


@method_decorator([session_required], name='dispatch')     
class PoliticianDetailAjax(View):

    def get(self, request, pk=None):
        search = request.GET.get("search")

        if search:
            users = User.objects.filter(
                Q(first_name__icontains=search) |
                Q(last_name__icontains=search)
            )[:10]

            data = [
                {
                    "id": u.id,
                    "name": f"{u.first_name} {u.last_name}",
                    "photo": u.profile_photo.url if u.profile_photo else ""
                }
                for u in users
            ]
            return JsonResponse({"results": data})

        user = get_object_or_404(User, id=pk)

        elections = election_history.objects.filter(user=user)
        education = Education_background.objects.filter(user=user)
        address = UserAddress.objects.filter(user=user).first()
    
        # Followers count
        followers_count = UserFollow.objects.filter(following=user, follower__is_active=True).count()

        # Following count
        following_count = UserFollow.objects.filter(follower=user, following__is_active=True).count()

        # Check if current user follows this politician
        is_following = False
        try:
            user_obj = User.objects.get(id=request.session['user_id'])
            if (len(UserFollow.objects.filter(following=user,follower=user_obj))) > 0:
                is_following = True
        except:
            pass
        html = render(
            request,
            "website/partials/politician_profile_card.html",
            {
                "user": user,
                "elections": elections,
                "education": education,
                "address": address,
                "followers_count": followers_count,
                "following_count": following_count,
                "is_following": is_following
            }
        ).content.decode("utf-8")

        return JsonResponse({"html": html})


@method_decorator([session_required], name='dispatch')     
class FollowUserView(View):

    def post(self, request): 
        
        try:
            user = User.objects.get(id=request.session['user_id'])   
            user_id = request.POST.get("user_id")
            following_user = get_object_or_404(User, id=user_id)
            if user == following_user:
                return JsonResponse({"status": "error", "message": "Cannot follow yourself"})
            obj, created = UserFollow.objects.get_or_create(
                follower=user,
                following=following_user
            )
            if created:
                return JsonResponse({"status": "followed"})
            else:
                obj.delete()
                return JsonResponse({"status": "unfollowed"})
        except Exception as e:
            return JsonResponse({"status": "error", "message": str(e)})    
            
class ContactUsViewset(View):
    template_name = "website/contact_us.html"

    def get(self, request, *args, **kwargs):
        context = {}
        return render(request, self.template_name, context)
    
    def post(self, request, *args, **kwargs):
        ContactUs.objects.create(
            name=request.POST.get("name"),
            email=request.POST.get("email"),
            phone=request.POST.get("phone"),
            subject=request.POST.get("subject"),
            message=request.POST.get("message"),
        )
        messages.success(request, "Message sent successfully!")
        return redirect(request.path)
    

@method_decorator([session_required], name='dispatch') 
class NewComplaintViewset(View):
    template_name = "website/new_complaint.html"

    def get(self, request, *args, **kwargs):
        user = User.objects.get(id=request.session['user_id'])
        regions = Region.objects.all()
        # Get leaders (politicians) prioritized by user's region
        users = User.objects.filter(
            role='politician'
        ).annotate(
            priority=Case(
                When(region=user.region, then=Value(0)),
                default=Value(1),
                output_field=IntegerField()
            )
        ).order_by('priority', 'first_name')
        complaints = Task.objects.filter(user=user, type='complaint').order_by('-created_at')
        context = {
            "regions": regions,
            "users": users,
            "user": user,
            "complaints": complaints,
        }
        return render(request, self.template_name, context)
    
    def post(self, request, *args, **kwargs):
        try:
            user = User.objects.get(id=request.session['user_id'])
            title = request.POST.get("title")
            officer_id = request.POST.get("officer_incharge")
            region_id = request.POST.get("region")
            description = request.POST.get("description")

            # hidden field (always 0 from form)
            progress = request.POST.get("progress", 0)

            # First file as primary document (optional)
            documents = request.FILES.getlist("document")
            document = documents[0] if documents else None

            # --- fetch relations safely ---
            officer = User.objects.filter(id=officer_id).first()
            region = Region.objects.filter(id=region_id).first()

            # --- create complaint ---
            task = Task.objects.create(
                user=user,
                title=title,
                officer_incharge=officer,
                region=region,
                start_date=dt.now().date(),
                description=description,
                progress=progress,
                document=document,
                type="complaint",
            )
            # Save additional attachments
            for img in documents[1:]:
                task_attachments.objects.create(task=task, document=img)
            notify_task_submission(task, "complaint", "complaint")

            messages.success(request, "Complaint created successfully")

            # Return JSON for AJAX requests
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                from django.http import JsonResponse
                return JsonResponse({'status': 'success', 'redirect_url': request.path})
            return redirect(request.path)
        except Exception as e:
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                from django.http import JsonResponse
                return JsonResponse({'status': 'error', 'message': str(e)}, status=400)
            messages.error(request, "An error occurred. Please try again.")
            return redirect('/login/')

@method_decorator([session_required], name='dispatch') 
class NewSuggestionViewset(View):
    template_name = "website/new_suggestion.html"

    def get(self, request, *args, **kwargs):
        try:
            user = User.objects.get(id=request.session['user_id'])
            regions = Region.objects.all()
            users = User.objects.filter(role="politician", is_active=True).annotate(
                priority=Case(
                    When(region=user.region, then=Value(0)),
                    default=Value(1),
                    output_field=IntegerField()
                )
            ).order_by('priority', 'first_name')
            suggestions = Task.objects.filter(user=user, type='suggestion').order_by('-created_at')
            context = {
                "regions": regions,
                "users": users,
                "user": user,
                "suggestions": suggestions,
            }
            return render(request, self.template_name, context)
        except:
            return redirect('/login/')

    def post(self, request, *args, **kwargs):
        try:
            user = User.objects.get(id=request.session['user_id'])
            title = request.POST.get("title")
            officer_id = request.POST.get("officer_incharge")
            region_id = request.POST.get("region")
            description = request.POST.get("description")
            progress = request.POST.get("progress", 0)

            documents = request.FILES.getlist("document")
            document = documents[0] if documents else None

            officer = User.objects.filter(id=officer_id).first()
            region = Region.objects.filter(id=region_id).first()

            task = Task.objects.create(
                user=user,
                title=title,
                officer_incharge=officer,
                region=region,
                start_date=dt.now().date(),
                description=description,
                progress=progress,
                document=document,
                type="suggestion",
            )
            for img in documents[1:]:
                task_attachments.objects.create(task=task, document=img)
            notify_task_submission(task, "suggestion", "suggestion")

            messages.success(request, "Suggestion created successfully")

            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                from django.http import JsonResponse
                return JsonResponse({'status': 'success', 'redirect_url': request.path})
            return redirect(request.path)
        except Exception as e:
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                from django.http import JsonResponse
                return JsonResponse({'status': 'error', 'message': str(e)}, status=400)
            return redirect('/login/')

@method_decorator([session_required], name='dispatch') 
class MyComplaintsViewset(View):
    template_name = "website/my_complaints.html"

    def get(self, request, *args, **kwargs):
        try:
            User.objects.get(id=request.session['user_id'])

            complaints = Task.objects.filter(type='complaint',user_id=request.session.get('user_id')
            ).select_related('region', 'officer_incharge').prefetch_related(
                'replies'
            ).order_by('-created_at')

            all_count = complaints.count()
            active_count = complaints.filter(status=True).count()
            resolved_count = complaints.filter(status=False).count()
            high_count = complaints.filter(priority='high').count()

            return render(request, self.template_name, {
                "complaints": complaints,
                "all_count": all_count,
                "active_count": active_count,
                "resolved_count": resolved_count,
                "high_count": high_count,
            })

        except:
            return redirect('/login/')

@method_decorator([session_required], name='dispatch')         
class MySuggestionsViewset(View):
    template_name = "website/my_suggestions.html"

    def get(self, request, *args, **kwargs):
        try:
            User.objects.get(id=request.session['user_id'])
            suggestions = Task.objects.filter(type='suggestion', user_id=request.session.get('user_id')).select_related('region', 'officer_incharge').prefetch_related('replies').order_by('-created_at')
            
            all_count = suggestions.count()
            active_count = suggestions.filter(status=True).count()
            resolved_count = suggestions.filter(status=False).count()
            high_count = suggestions.filter(priority='high').count()

            context = {
                "suggestions": suggestions,
                "all_count": all_count,
                "active_count": active_count,
                "resolved_count": resolved_count,
                "high_count": high_count,
            }
            return render(request, self.template_name, context)
        except:
            return redirect('/login/')
        
@method_decorator([session_required,admin_or_politician_required], name='dispatch') 
class BirthdayViewset(View):
    template_name = "web-admin/birthday.html"

    def get(self, request):
        try:
            User.objects.get(id=request.session['user_id'])
            today = date.today()
            selected_group = request.GET.get("group", "")

            users = User.objects.filter(dob__isnull=False).annotate(
                month=ExtractMonth('dob'),
                day=ExtractDay('dob')
            ).order_by('dob__month', 'dob__day', 'first_name')
            ensure_birthday_records(users)
            birthday_map = {
                item.user_id: item for item in Birthday.objects.select_related('user', 'wishgroup').filter(
                    user__dob__isnull=False
                )
            }

            birthdays = [birthday_map[u.id] for u in users if u.id in birthday_map]
            if selected_group:
                birthdays = [item for item in birthdays if str(item.wishgroup_id) == str(selected_group)]

            def sort_key(item):
                month_day = (item.user.dob.month, item.user.dob.day)
                today_key = (today.month, today.day)
                return (month_day < today_key, month_day[0], month_day[1], item.user.first_name.lower())

            birthdays = sorted(birthdays, key=sort_key)
            today_birthday = [item for item in birthdays if item.user.dob.month == today.month and item.user.dob.day == today.day]
            upcoming_birthdays = [item for item in birthdays if not (item.user.dob.month == today.month and item.user.dob.day == today.day)]
            favorite_birthday = [item for item in birthdays if item.is_favorite]

            context = {
                "today_birthday": today_birthday,
                "upcoming_birthdays": upcoming_birthdays,
                "favorite_birthdays": favorite_birthday,
                "wish_groups": Wishgroup.objects.all().order_by("name"),
                "wish_templates": WishTemplate.objects.select_related("created_by").all(),
                "recent_birthday_wishes": BirthdayWish.objects.select_related("birthday__user", "sender", "template")[:20],
                "selected_group": selected_group,
            }

            return render(request, self.template_name, context)

        except:
            return redirect('/login/')

    def post(self, request):
        action = request.POST.get("action")
        sender = User.objects.get(id=request.session['user_id'])

        if action == "assign_group":
            birthday_ids = request.POST.getlist("birthday_ids")
            wishgroup_id = request.POST.get("wishgroup")
            if birthday_ids and wishgroup_id:
                Birthday.objects.filter(id__in=birthday_ids).update(wishgroup_id=wishgroup_id)
                messages.success(request, "Wish group assigned successfully.")

        elif action == "schedule":
            birthday_ids = request.POST.getlist("birthday_ids")
            target_mode = (request.POST.get("target_mode") or "").strip()
            wishgroup_id = request.POST.get("wishgroup")
            template, message = resolve_birthday_message(
                request.POST.get("template_id"),
                request.POST.get("message"),
            )
            schedule_date = request.POST.get("schedule_date")
            time = request.POST.get("time")

            targets = list(get_birthday_targets(birthday_ids, target_mode, wishgroup_id))
            if targets and message and time and schedule_date:
                for birthday in targets:
                    if wishgroup_id:
                        birthday.wishgroup_id = wishgroup_id
                        birthday.save(update_fields=["wishgroup"])
                    BirthdaySchedule.objects.create(
                        birthday=birthday,
                        sender=sender,
                        message=message,
                        schedule_date=schedule_date,
                        scheduled_time=time
                    )
                messages.success(request, "Birthday wish scheduled successfully.")

        elif action == "create_template":
            name = (request.POST.get("name") or "").strip()
            message = (request.POST.get("message") or "").strip()
            if name and message:
                WishTemplate.objects.create(
                    name=name,
                    message=message,
                    created_by=sender,
                )
                messages.success(request, "Wish template created successfully.")

        return redirect("birthday")


@method_decorator([session_required,admin_or_politician_required], name='dispatch')     
class SendWishView(View):
    def post(self, request):
        sender = User.objects.get(id=request.session['user_id'])
        birthday_ids = request.POST.getlist("birthday_ids")
        birthday_id = request.POST.get("birthday_id")
        target_mode = (request.POST.get("target_mode") or "").strip()
        wishgroup_id = request.POST.get("wishgroup")
        template, final_message = resolve_birthday_message(
            request.POST.get("template_id"),
            request.POST.get("message"),
        )

        try:
            if birthday_id and not birthday_ids:
                birthday_ids = [birthday_id]

            birthdays = list(get_birthday_targets(birthday_ids, target_mode, wishgroup_id))
            if wishgroup_id and birthdays:
                Birthday.objects.filter(id__in=[birthday.id for birthday in birthdays]).update(wishgroup_id=wishgroup_id)

            if not final_message:
                return JsonResponse({"status": "error", "message": "Select a template or enter a message."}, status=400)
            if not birthdays:
                return JsonResponse({"status": "error", "message": "No birthday recipients found."}, status=400)

            create_birthday_wish_records(
                birthdays=birthdays,
                sender=sender,
                template=template,
                message=final_message,
            )

            return JsonResponse({
                "status": "success",
                "message": f"Wish sent successfully to {len(birthdays)} recipient(s)."
            })

        except Birthday.DoesNotExist:
            return JsonResponse({"status": "error", "message": "Invalid user"})

@method_decorator([session_required,admin_or_politician_required], name='dispatch') 
class ToggleFavoriteView(View):
    def post(self, request):
        birthday_id = request.POST.get("birthday_id")

        b = Birthday.objects.get(id=birthday_id)
        b.is_favorite = not b.is_favorite
        b.save()

        return JsonResponse({
            "status": "success",
            "is_favorite": b.is_favorite
        })

@method_decorator([session_required], name='dispatch') 
class ReplyWishView(View):
    def post(self, request):
        message = request.POST.get("message")
        sender = User.objects.get(id=request.session['user_id'])
        wish_type = request.POST.get("wish_type") or "birthday_schedule"
        reference_id = request.POST.get("reference_id") or request.POST.get("schedule_id")

        if wish_type == "birthday_wish":
            wish = get_object_or_404(BirthdayWish.objects.select_related("birthday__user", "sender"), id=reference_id)
            if message:
                wish.reply_message = message
                wish.replied_at = timezone.now()
                wish.save(update_fields=["reply_message", "replied_at"])
                if wish.sender:
                    try:
                        create_notification(
                            recipient=wish.sender,
                            sender=sender,
                            module="birthday",
                            title="Birthday wish replied",
                            message=f"{wish.birthday.user.first_name} {wish.birthday.user.last_name} replied: {message}",
                            action_url="/notifications/",
                            reference_type="birthday_wish",
                            reference_id=wish.id,
                        )
                    except DatabaseError:
                        pass
        else:
            schedule = get_object_or_404(BirthdaySchedule.objects.select_related("birthday__user", "sender"), id=reference_id)
            if message:
                schedule.reply_message = message
                schedule.replied_at = timezone.now()
                schedule.save(update_fields=["reply_message", "replied_at"])
                if schedule.sender:
                    try:
                        create_notification(
                            recipient=schedule.sender,
                            sender=sender,
                            module="birthday",
                            title="Birthday wish replied",
                            message=f"{schedule.birthday.user.first_name} {schedule.birthday.user.last_name} replied: {message}",
                            action_url="/notifications/",
                            reference_type="birthday_schedule",
                            reference_id=schedule.id,
                        )
                    except DatabaseError:
                        pass

        return JsonResponse({"status": "success"})              

@method_decorator([session_required,admin_or_politician_required], name='dispatch') 
class CreateWishGroupView(View):
    def post(self, request):
        name = request.POST.get("name")

        if name:
            Wishgroup.objects.create(name=name)

        return redirect("birthday")     

@method_decorator([session_required, admin_or_politician_required], name='dispatch')
class SearchUserView(View):
    def get(self, request):
        query = request.GET.get('q', '').strip()
        group_id = request.GET.get('group_id', '')

        if len(query) < 2:
            return JsonResponse({'users': []})

        # Search by name or mobile
        users = User.objects.filter(
            dob__isnull=False
        ).filter(
            Q(first_name__icontains=query) |
            Q(last_name__icontains=query) |
            Q(contact_no__icontains=query) |
            Q(username__icontains=query)
        ).exclude(id=request.session['user_id'])[:10]

        # Get already-in-group user IDs to optionally flag them
        existing_ids = set(
            Birthday.objects.filter(wishgroup_id=group_id).values_list('user_id', flat=True)
        ) if group_id else set()

        result = []
        for u in users:
            result.append({
                'id': u.id,
                'name': f"{u.first_name} {u.last_name}".strip(),
                'username': u.username,
                'mobile': getattr(u, 'mobile_no', '') or '',
                'photo': u.profile_photo.url if u.profile_photo else '',
                'already_in_group': u.id in existing_ids,
            })

        return JsonResponse({'users': result})


@method_decorator([session_required, admin_or_politician_required], name='dispatch')
class AddMemberToGroupView(View):
    def post(self, request):
        user_id = request.POST.get('user_id')
        group_id = request.POST.get('group_id')

        if not user_id or not group_id:
            return JsonResponse({'status': 'error', 'message': 'Missing user_id or group_id'}, status=400)

        try:
            user = User.objects.get(id=user_id)
            group = Wishgroup.objects.get(id=group_id)
        except (User.DoesNotExist, Wishgroup.DoesNotExist):
            return JsonResponse({'status': 'error', 'message': 'User or group not found'}, status=404)

        # Get or create birthday record for this user
        birthday, created = Birthday.objects.get_or_create(
            user=user,
            defaults={'wishgroup': group}
        )

        if not created:
            # Already exists — just update group
            birthday.wishgroup = group
            birthday.save(update_fields=['wishgroup'])

        return JsonResponse({
            'status': 'success',
            'message': f'{user.first_name} added to {group.name}',
            'created': created
        })


@method_decorator([session_required, admin_or_politician_required], name='dispatch')
class AssignGroupSingleView(View):
    def post(self, request):
        birthday_id = request.POST.get('birthday_id')
        wishgroup_id = request.POST.get('wishgroup')

        if not birthday_id or not wishgroup_id:
            return JsonResponse({'status': 'error', 'message': 'Missing fields'}, status=400)

        try:
            birthday = Birthday.objects.get(id=birthday_id)
            birthday.wishgroup_id = wishgroup_id
            birthday.save(update_fields=['wishgroup'])
            return JsonResponse({'status': 'success'})
        except Birthday.DoesNotExist:
            return JsonResponse({'status': 'error', 'message': 'Birthday not found'}, status=404)


@method_decorator([session_required, admin_or_politician_required], name='dispatch')
class CreateTemplateAjaxView(View):
    """Handles template creation via AJAX (from wish modal)"""
    def post(self, request):
        name = (request.POST.get('name') or '').strip()
        message = (request.POST.get('message') or '').strip()

        if not name or not message:
            return JsonResponse({'status': 'error', 'message': 'Name and message are required'}, status=400)

        try:
            sender = User.objects.get(id=request.session['user_id'])
            template = WishTemplate.objects.create(
                name=name,
                message=message,
                created_by=sender,
            )
            return JsonResponse({
                'status': 'success',
                'template': {
                    'id': template.id,
                    'name': template.name,
                    'message': template.message,
                }
            })
        except Exception as e:
            return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@method_decorator([session_required, admin_or_politician_required], name='dispatch')
class GetGroupMembersView(View):
    """Returns birthday members for a group as JSON (for dynamic rendering)"""
    def get(self, request):
        group_id = request.GET.get('group_id', '')
        if not group_id:
            return JsonResponse({'members': []})

        today = date.today()
        birthdays = Birthday.objects.filter(
            wishgroup_id=group_id,
            user__dob__isnull=False
        ).select_related('user', 'wishgroup')

        members = []
        for b in birthdays:
            members.append({
                'id': b.id,
                'name': f"{b.user.first_name} {b.user.last_name}".strip(),
                'username': b.user.username,
                'designation': getattr(b.user, 'designation', '') or '',
                'dob': b.user.dob.strftime('%b %d') if b.user.dob else '',
                'photo': b.user.profile_photo.url if b.user.profile_photo else '',
                'is_today': b.user.dob.month == today.month and b.user.dob.day == today.day,
                'is_favorite': b.is_favorite,
                'group_id': str(b.wishgroup_id),
            })

        return JsonResponse({'members': members})             
        


#---------------visitor managment views------------------

@method_decorator([session_required], name='dispatch') 
class RequestAppointmentView(View):
    def get(self, request):
        try:
            user = User.objects.get(id=request.session['user_id'])
            politicians = User.objects.filter(
                role='politician'
            ).annotate(
                priority=Case(
                    When(region=user.region, then=Value(0)),
                    default=Value(1),
                    output_field=IntegerField()
                )
            ).order_by('priority', 'first_name')
            return render(request, "website/request_appointment.html", { "politicians": politicians,"user":user})        
        except:
            messages.error(request, "Please login to request appointment")
            return redirect('/login/')

    def post(self, request):
        try:
            user = User.objects.get(id=request.session['user_id'])
            politician_id = request.POST.get("politician")
            visit_date = request.POST.get("visit_date")
            duration = request.POST.get("duration")
            total_persons = request.POST.get("total_persons")
            purpose = request.POST.get("purpose")
            location = request.POST.get("location")
            print(f"DEBUG: Appointment submission - Politician: {politician_id}, Date: {visit_date}, User: {user.id}")

            appointment = Appointment.objects.create(
                user=user,
                politician_id=politician_id,
                duration=duration,
                total_persons=total_persons,
                purpose=purpose,
                requested_location=location,
                requested_visit_date=visit_date,
                sent_at=timezone.now()
            )

            # visitors
            names = request.POST.getlist("visitor_name[]")
            mobiles = request.POST.getlist("visitor_mobile[]")
            aadhar_no = request.POST.getlist("visitor_aadhar[]")
            designations = request.POST.getlist("visitor_designation[]")
            locations = request.POST.getlist("visitor_location[]")

            for n, m, a, d, loc in zip(names, mobiles, aadhar_no, designations, locations):
                if n and m:
                    AppointmentVisitor.objects.create(
                        appointment=appointment,
                        name=n,
                        mobile=m,
                        aadhar_no=a,
                        designation=d,
                        location=loc
                    )
            create_notification(
                recipient=appointment.politician,
                sender=user,
                module="appointment",
                title="New appointment request",
                message=f"{user.first_name} {user.last_name} requested an appointment for {appointment.visit_date}.",
                action_url="/appointments/",
                reference_type="appointment",
                reference_id=appointment.id,
            )
            return redirect("my_appointments")
        except:
            messages.error(request, "Please login to request appointment")
            return redirect('/login/')


@method_decorator([session_required], name='dispatch')
class RequestInvitationView(View):
    def get(self, request):
        try:
            user = User.objects.get(id=request.session['user_id'])
            politicians = User.objects.filter(role='politician').order_by('first_name', 'last_name')
            return render(request, "website/request_invitation.html", {"politicians": politicians, "user": user})
        except Exception as e:
            print(f"Error in RequestInvitationView GET: {e}")
            messages.error(request, "Please login to request an invitation")
            return redirect('/login/')

    def post(self, request):
        try:
            user = User.objects.get(id=request.session['user_id'])
            politician_id = request.POST.get("politician")
            
            invitation_type = request.POST.get("invitation_type", "General")
            raw_message = request.POST.get("message", "")
            final_message = f"Type: {invitation_type}\n\n{raw_message}" if raw_message else f"Type: {invitation_type}"

            invitation = Invitation.objects.create(
                sender=user,
                politician_id=politician_id,
                location=request.POST.get("location", ""),
                date=request.POST.get("date"),
                time=request.POST.get("time"),
                message=final_message,
            )

            for attachment in request.FILES.getlist("attachments[]"):
                Invitationattachment.objects.create(
                    invitation=invitation,
                    document=attachment,
                )

            create_notification(
                recipient=invitation.politician,
                sender=user,
                module="invitation",
                title="New invitation request",
                message=f"{user.first_name} {user.last_name} sent an invitation for {invitation.date}.",
                action_url="/invitations/",
                reference_type="invitation",
                reference_id=invitation.id,
            )

            return redirect("my_invitations")
        except Exception as e:
            print(f"Error in RequestInvitationView POST: {e}")
            messages.error(request, "Unable to create invitation. Please try again.")
            return redirect('/login/')


@method_decorator([session_required], name='dispatch')     
class MyAppointmentsView(View):
    def get(self, request):
        try:
            user = User.objects.get(id=request.session['user_id'])
            appointments = Appointment.objects.filter(user=user).select_related("politician").order_by("-created_at")
            
            all_count = appointments.count()
            pending_count = appointments.filter(status="pending").count()
            approved_count = appointments.filter(status="approved").count()
            
            today = timezone.now().date()
            today_count = appointments.filter(visit_date=today).count()
            
            context = {
                "appointments": appointments,
                "all_count": all_count,
                "pending_count": pending_count,
                "approved_count": approved_count,
                "today_count": today_count,
                "today": today,
            }
            return render(request, "website/my_appointments.html", context)
        except Exception as e:
            print(f"Error in MyAppointmentsView: {e}")
            messages.error(request, "Please login to view your appointments")
            return redirect('/login/')    


@method_decorator([session_required], name='dispatch')
class MyInvitationsView(View):
    def get(self, request):
        try:
            user = User.objects.get(id=request.session['user_id'])
            invitations = Invitation.objects.filter(sender=user).select_related("politician").prefetch_related("attachments").order_by("-created_at")
            
            all_count = invitations.count()
            pending_count = invitations.filter(approval_status="pending").count()
            approved_count = invitations.filter(approval_status="approved").count()
            
            today = timezone.now().date()
            today_count = invitations.filter(date=today).count()

            context = {
                "invitations": invitations,
                "user": user,
                "all_count": all_count,
                "pending_count": pending_count,
                "approved_count": approved_count,
                "today_count": today_count,
                "today": today,
            }
            return render(request, "website/my_invitations.html", context)
        except Exception as e:
            print(f"Error in MyInvitationsView: {e}")
            messages.error(request, "Please login to view your invitations")
            return redirect('/login/')


@method_decorator([session_required,admin_or_politician_required], name='dispatch')
class AdminInvitationsView(View):
    def get(self, request):
        tab = request.GET.get("tab", "all")
        current_user = User.objects.get(id=request.session['user_id'])
        owner = effective_politician_for(current_user)

        if current_user.role in ['politician', 'politician_staff']:
            invitations = Invitation.objects.filter(politician=owner)
        else:
            invitations = Invitation.objects.all()

        if tab == "pending":
            invitations = invitations.filter(approval_status="pending")
        elif tab == "approved":
            invitations = invitations.filter(approval_status="approved")
        elif tab == "rejected":
            invitations = invitations.filter(approval_status="rejected")

        invitations = invitations.select_related("sender", "politician").prefetch_related("attachments").order_by("-created_at")

        for invitation in invitations:
            invitation.notifications = Notification.objects.filter(
                module="invitation",
                reference_id=invitation.id
            ).order_by("-created_at")

        context = {
            "invitations": invitations,
            "tab": tab,
            "current_user": current_user,
            "all_count": Invitation.objects.count(),
            "pending_count": Invitation.objects.filter(approval_status="pending").count(),
            "approved_count": Invitation.objects.filter(approval_status="approved").count(),
            "rejected_count": Invitation.objects.filter(approval_status="rejected").count(),
        }
        return render(request, "web-admin/invitations.html", context)


@method_decorator([session_required,admin_or_politician_required], name='dispatch')
class UpdateInvitationStatusView(View):
    def post(self, request):
        invitation_id = request.POST.get("id")
        action = request.POST.get("action")

        invitation = Invitation.objects.get(id=invitation_id)
        current_user = User.objects.get(id=request.session['user_id'])
        if current_user.role in ['politician', 'politician_staff'] and invitation.politician_id != effective_politician_for(current_user).id:
            return JsonResponse({"status": "error", "message": "Access denied"}, status=403)

        if action == "approve":
            invitation.approval_status = "approved"
            invitation.approved_at = timezone.now()
            invitation.save()
            create_notification(
                recipient=invitation.sender,
                sender=invitation.politician,
                module="invitation",
                title="Invitation approved",
                message=f"Your invitation for {invitation.date} has been approved.",
                action_url="/my-invitations/",
                reference_type="invitation",
                reference_id=invitation.id,
            )
        elif action == "reject":
            invitation.approval_status = "rejected"
            invitation.save()
            create_notification(
                recipient=invitation.sender,
                sender=invitation.politician,
                module="invitation",
                title="Invitation rejected",
                message=f"Your invitation for {invitation.date} has been rejected.",
                action_url="/my-invitations/",
                reference_type="invitation",
                reference_id=invitation.id,
            )
        else:
            return JsonResponse({"status": "error", "message": "Unknown action."}, status=400)

        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return JsonResponse({"status": "success"})
        return redirect('/invitations/')


@method_decorator([session_required,admin_or_politician_required], name='dispatch') 
class AdminAppointmentsView(View):
    def get(self, request):
        tab = request.GET.get("tab", "all")
        today = timezone.now().date()
        current_user = User.objects.get(id=request.session['user_id'])
        owner = effective_politician_for(current_user)

        # Base queryset - filter by politician if current user is one
        if current_user.role in ['politician', 'politician_staff']:
            all_appointments = Appointment.objects.filter(politician=owner)
        else:
            all_appointments = Appointment.objects.all()

        # Filtering for the current view
        if tab == "today":
            appointments = all_appointments.filter(visit_date=today)
        elif tab == "today_received":
            appointments = all_appointments.filter(sent_at__date=today)
        elif tab == "pending":
            appointments = all_appointments.filter(status="pending")
        elif tab == "approved":
            appointments = all_appointments.filter(status="approved")
        elif tab == "rejected":
            appointments = all_appointments.filter(status="rejected")
        else:
            appointments = all_appointments

        appointments = appointments.select_related("user", "politician")\
            .prefetch_related("visitors").order_by("-created_at")

        for appointment in appointments:
            appointment.notifications = Notification.objects.filter(
                module="appointment",
                reference_id=appointment.id
            ).order_by("-created_at")

        context = {
            "appointments": appointments,
            "tab": tab,
            "politicians": User.objects.filter(role="politician", id=owner.id).order_by("first_name", "last_name") if current_user.role in ['politician', 'politician_staff'] else User.objects.filter(role="politician").order_by("first_name", "last_name"),
            "current_user": current_user,
            "all_count": all_appointments.count(),
            "pending_count": all_appointments.filter(status="pending").count(),
            "approved_count": all_appointments.filter(status="approved").count(),
            "today_count": all_appointments.filter(visit_date=today).count(),
            "today": today,
        }

        return render(request, "web-admin/appointments.html", context)            
    
    def post(self, request):

            user_id = request.POST.get("user_id")
            has_assoc = request.POST.get("has_association") == "on"

            if not user_id:
                profession_val = request.POST.get("designation", "")
                professions_list = [p.strip() for p in profession_val.split(",") if p.strip()] if profession_val else []
                user = User.objects.create(
                    username=request.POST.get("username"),
                    email=request.POST.get("email"),
                    first_name=request.POST.get("first_name"),
                    last_name=request.POST.get("last_name"),
                    password=request.POST.get("password"),
                    aadhaar=request.POST.get("aadhar"),
                    contact_no=request.POST.get("contact_no"),
                    profession=professions_list,
                    designation=request.POST.get("party_designation", "") if (has_assoc and request.POST.get("party_designation")) else "",
                    professional_domain=request.POST.get("professional_domain", "") if has_assoc else "",
                    professional_designation=request.POST.get("professional_designation", "") if has_assoc else "",
                    party_name=request.POST.get("party_name", "") if has_assoc else "",
                    party_designation=request.POST.get("party_designation", "") if has_assoc else "",
                    address=request.POST.get("address"),
                    state=request.POST.get("state"),
                    district=request.POST.get("district"),
                    pin_code=request.POST.get("pincode"),
                )
            else:
                user = User.objects.get(id=user_id)
                # Update existing user details
                if "first_name" in request.POST:
                    user.first_name = request.POST.get("first_name")
                if "last_name" in request.POST:
                    user.last_name = request.POST.get("last_name")
                if "aadhar" in request.POST:
                    user.aadhaar = request.POST.get("aadhar")
                if "contact_no" in request.POST:
                    user.contact_no = request.POST.get("contact_no")
                
                if "designation" in request.POST:
                    # Save the Profession input value to user.profession JSON list
                    profession_val = request.POST.get("designation", "")
                    user.profession = [p.strip() for p in profession_val.split(",") if p.strip()] if profession_val else []
                
                if "has_association" in request.POST:
                    if has_assoc:
                        if "professional_domain" in request.POST:
                            user.professional_domain = request.POST.get("professional_domain") or ""
                        if "professional_designation" in request.POST:
                            user.professional_designation = request.POST.get("professional_designation") or ""
                        if "party_name" in request.POST:
                            user.party_name = request.POST.get("party_name") or ""
                        if "party_designation" in request.POST:
                            user.party_designation = request.POST.get("party_designation") or ""
                            if user.party_designation:
                                user.designation = user.party_designation
                    else:
                        user.professional_domain = ""
                        user.professional_designation = ""
                        user.party_name = ""
                        user.party_designation = ""
                        user.designation = ""

                if "address" in request.POST:
                    user.address = request.POST.get("address")
                if "state" in request.POST:
                    user.state = request.POST.get("state")
                if "district" in request.POST:
                    user.district = request.POST.get("district")
                if "pincode" in request.POST:
                    user.pin_code = request.POST.get("pincode")
                user.save()

            current_user = User.objects.get(id=request.session['user_id'])
            owner = effective_politician_for(current_user)
            politician_id = owner.id if current_user.role in ['politician', 'politician_staff'] else request.POST.get("politician")

            appointment = Appointment.objects.create(
                user=user,
                politician_id=politician_id,
                duration=request.POST.get("duration"),
                requested_location=request.POST.get("location"),
                requested_visit_date=request.POST.get("visit_date"),
                requested_end_date=request.POST.get("end_date"),
                total_persons= 0 if request.POST.get("total_persons") == '' else request.POST.get("total_persons"),
                purpose=request.POST.get("purpose"),
                priority=request.POST.get("priority"),
                connect_via=request.POST.get("connect_via"),
                reference=request.POST.get("reference"),
                sent_at=timezone.now()
            )

            # visitors
            names = request.POST.getlist("visitor_name[]")
            mobiles = request.POST.getlist("visitor_mobile[]")
            aadhars = request.POST.getlist("visitor_aadhar[]")
            designations = request.POST.getlist("visitor_designation[]")
            locations = request.POST.getlist("visitor_location[]")

            for i in range(len(names)):
                if names[i]:
                    AppointmentVisitor.objects.create(
                        appointment=appointment,
                        name=names[i],
                        mobile=mobiles[i],
                        aadhar_no=aadhars[i],
                        designation=designations[i] if i < len(designations) else "",
                        location=locations[i] if i < len(locations) else ""
                    )
            create_notification(
                recipient=appointment.user,
                sender=appointment.politician,
                module="appointment",
                title="Appointment created",
                message=f"Your appointment for {appointment.visit_date} has been created.",
                action_url="/my-appointments/",
                reference_type="appointment",
                reference_id=appointment.id,
            )

            return JsonResponse({"status": "success"}) 

@method_decorator([session_required,admin_or_politician_required], name='dispatch')
class RemoveVisitorView(View): 
    def post(self, request):
        visitor_id = request.POST.get("visitor_id")
        AppointmentVisitor.objects.filter(id=visitor_id).update(is_allowed=False)
        return JsonResponse({"status": "success"})           


@method_decorator([session_required], name='dispatch') 
class SearchUsersView(View):
    def get(self, request):
        q = request.GET.get("q", "")
        users = User.objects.filter(
            Q(role__in=['user', 'politician']),
            ~Q(id=request.session.get('user_id')),
            Q(username__icontains=q) |
            Q(first_name__icontains=q) |
            Q(last_name__icontains=q) |
            Q(aadhaar__icontains=q)|
            Q(contact_no__icontains=q)
        )[:10]
        data = []

        for u in users:
            history = Appointment.objects.filter(user=u).order_by('-visit_date')[:5]

            history_data = [
                {
                    "date": str(h.visit_date),
                    "time": str(h.visit_time),
                    "status": h.status
                }
                for h in history
            ]

            data.append({
                "id": u.id,
                "name": f"{u.first_name} {u.last_name}",
                "username": u.username,
                "contact_no": u.contact_no,
                "aadhaar": u.aadhaar,
                "designation": u.designation,
                "profession": ", ".join(u.profession) if isinstance(u.profession, list) else (u.profession or ""),
                "professional_domain": u.professional_domain or "",
                "professional_designation": u.professional_designation or "",
                "party_name": u.party_name or "",
                "party_designation": u.party_designation or "",
                "address": u.address,
                "state": u.state,
                "district": u.district,
                "pin_code": u.pin_code,
                "role": u.role,
                "history": history_data
            })

        return JsonResponse(data, safe=False)  



@method_decorator([session_required,admin_or_politician_required], name='dispatch') 
class UpdateAppointmentStatusView(View):

    def post(self, request):

        appointment_id = request.POST.get("id")
        action = request.POST.get("action")

        appointment = Appointment.objects.get(id=appointment_id)
        current_user = User.objects.get(id=request.session['user_id'])
        if current_user.role in ['politician', 'politician_staff'] and appointment.politician_id != effective_politician_for(current_user).id:
            return JsonResponse({"status": "error", "message": "Access denied"}, status=403)

        if action == "approve":

            appointment.status = "approved"

            # get values
            visit_time = request.POST.get("time")
            duration = int(request.POST.get("duration") or 0)
            final_location = request.POST.get("location")
            final_date = request.POST.get("date")
            if final_date and isinstance(final_date, str):
                final_date = dt.strptime(final_date, "%Y-%m-%d").date()
            
            # handle visitor clearance
            allowed_ids = request.POST.get("allowed_visitors", "").split(",")
            denied_ids = request.POST.get("denied_visitors", "").split(",")
            
            if allowed_ids:
                AppointmentVisitor.objects.filter(id__in=[i for i in allowed_ids if i]).update(is_allowed=True)
            if denied_ids:
                AppointmentVisitor.objects.filter(id__in=[i for i in denied_ids if i]).update(is_allowed=False)

            appointment.visit_time = visit_time
            appointment.visit_date = final_date
            appointment.duration = duration
            appointment.location = final_location
            appointment.approved_at = timezone.now()
            appointment.save()

            # ================= CREATE SCHEDULE =================

            # combine date + time
            start_dt = dt.combine(
                appointment.visit_date,
                dt.strptime(visit_time, "%H:%M").time()
            )

            # make timezone aware (important)
            start_dt = timezone.make_aware(start_dt)

            # calculate end time
            end_dt = start_dt + timedelta(minutes=duration)

            # create schedule
            Schedule.objects.create(
                user=appointment.politician,  
                title=f"Appointment with {appointment.user.first_name}",
                schedule_type="event",
                category="Appointment",
                status="occupied",
                priority="medium",
                date=appointment.visit_date,
                location=final_location or "",
                description=appointment.purpose or "",
                start_datetime=start_dt,
                end_datetime=end_dt
            )
            
            cleared_visitors = appointment.visitors.filter(is_allowed=True).count()
            msg = f"Your appointment on {appointment.visit_date} was approved for {visit_time}."
            if cleared_visitors > 0:
                msg += f" {cleared_visitors} visitors cleared."

            create_notification(
                recipient=appointment.user,
                sender=appointment.politician,
                module="appointment",
                title="Appointment approved",
                message=msg,
                action_url="/my-appointments/",
                reference_type="appointment",
                reference_id=appointment.id,
            )

        elif action == "reject":

            appointment.status = "rejected"
            appointment.save()

            # ================= DELETE SCHEDULE =================
            Schedule.objects.filter(
                user=appointment.politician,
                title=f"Appointment with {appointment.user.first_name}",
                date=appointment.visit_date
            ).delete()
            create_notification(
                recipient=appointment.user,
                sender=appointment.politician,
                module="appointment",
                title="Appointment rejected",
                message=f"Your appointment request for {appointment.visit_date} was rejected.",
                action_url="/my-appointments/",
                reference_type="appointment",
                reference_id=appointment.id,
            )

        return JsonResponse({"status": "success"})


@method_decorator([session_required], name='dispatch') 
class UserAppointmentHistory(View):
    def get(self,request):
        user_id = request.GET.get("user_id")
        id = request.GET.get("id")
        if not user_id:
            return JsonResponse({"error": "user_id is required"}, status=400)

        appointments = Appointment.objects.filter(user_id=user_id)
        
        current_user = User.objects.get(id=request.session['user_id'])
        if current_user.role in ['politician', 'politician_staff']:
            owner = effective_politician_for(current_user)
            appointments = appointments.filter(politician=owner)
            
        appointments = appointments.order_by('-created_at')

        data = []

        for a in appointments:
            vistor_history = []
            for vistor in AppointmentVisitor.objects.filter(mobile__in=AppointmentVisitor.objects.filter(appointment=a,is_allowed=True).values_list("mobile", flat=True)):
                vistor_history.append({
                    "name": vistor.name,
                    "mobile": vistor.mobile,
                    "visit_date": vistor.appointment.visit_date.strftime("%d-%m-%Y") if vistor.appointment.visit_date else (vistor.appointment.requested_visit_date.strftime("%d-%m-%Y") if vistor.appointment.requested_visit_date else ""),
                })
            data.append({
                "id": a.id,
                "visit_date": a.visit_date.strftime("%d-%m-%Y") if a.visit_date else (a.requested_visit_date.strftime("%d-%m-%Y") if a.requested_visit_date else ""),
                "visit_time": a.visit_time.strftime("%H:%M") if a.visit_time else "",
                "status": a.status,
                "total_persons": a.total_persons,
                "purpose": a.purpose or "",
                "visitor_history": vistor_history
            })

        return JsonResponse(data, safe=False)   


@method_decorator([session_required, admin_or_politician_required], name='dispatch')
class AppointmentRescheduleView(View):
    template_name = "web-admin/appointment_reschedule.html"

    def _get_appointment(self, request, pk):
        current_user = User.objects.get(id=request.session['user_id'])
        qs = Appointment.objects.select_related("user", "politician").prefetch_related("visitors")
        if current_user.role in ['politician', 'politician_staff']:
            qs = qs.filter(politician=effective_politician_for(current_user))
        return get_object_or_404(qs, pk=pk)

    def get(self, request, pk):
        appointment = self._get_appointment(request, pk)
        display_date = appointment.visit_date or appointment.requested_visit_date
        display_time = appointment.visit_time
        return render(request, self.template_name, {
            "appointment": appointment,
            "visitors": appointment.visitors.all(),
            "display_date": display_date,
            "display_time": display_time,
        })

    def post(self, request, pk):
        try:
            appointment = self._get_appointment(request, pk)
            visit_date = request.POST.get("visit_date")
            visit_time = request.POST.get("visit_time")
            duration = int(request.POST.get("duration") or appointment.duration or 30)
            location = request.POST.get("location", "")

            for visitor in appointment.visitors.all():
                allowed = request.POST.get(f"visitor_allow_{visitor.id}") == "on"
                if visitor.is_allowed != allowed:
                    visitor.is_allowed = allowed
                    visitor.save(update_fields=["is_allowed"])

            names = request.POST.getlist("visitor_name[]")
            mobiles = request.POST.getlist("visitor_mobile[]")
            aadhars = request.POST.getlist("visitor_aadhar[]")
            designations = request.POST.getlist("visitor_designation[]")
            locations = request.POST.getlist("visitor_location[]")
            indices = request.POST.getlist("new_visitor_index[]")

            for i in range(len(names)):
                if names[i].strip():
                    is_allowed = True
                    if i < len(indices):
                        idx = indices[i]
                        val = request.POST.get(f"new_visitor_allow_{idx}")
                        if val == "off":
                            is_allowed = False
                    AppointmentVisitor.objects.create(
                        appointment=appointment,
                        name=names[i].strip(),
                        mobile=mobiles[i] if i < len(mobiles) else "",
                        aadhar_no=aadhars[i] if i < len(aadhars) else "",
                        designation=designations[i] if i < len(designations) else "",
                        location=locations[i] if i < len(locations) else "",
                        is_allowed=is_allowed,
                    )

            allowed_count = appointment.visitors.filter(is_allowed=True).count()
            appointment.total_persons = max(1, 1 + allowed_count)

            if visit_date and visit_time:
                old_date = appointment.visit_date
                start_dt = dt.strptime(f"{visit_date} {visit_time}", "%Y-%m-%d %H:%M")
                start_dt = timezone.make_aware(start_dt)
                end_dt = start_dt + timedelta(minutes=duration)

                Schedule.objects.filter(
                    user=appointment.politician,
                    title=f"Appointment with {appointment.user.first_name}",
                    date=old_date,
                ).update(
                    date=visit_date,
                    start_datetime=start_dt,
                    end_datetime=end_dt,
                    location=location or "",
                )

                appointment.visit_date = visit_date
                appointment.visit_time = dt.strptime(visit_time, "%H:%M").time()
                appointment.duration = duration
                if location:
                    appointment.location = location
                appointment.save()

                create_notification(
                    recipient=appointment.user,
                    sender=appointment.politician,
                    module="appointment",
                    title="Appointment rescheduled",
                    message=f"Your appointment was moved to {visit_date} at {visit_time}.",
                    action_url="/my-appointments/",
                    reference_type="appointment",
                    reference_id=appointment.id,
                )
            else:
                appointment.save()

            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return JsonResponse({"status": "success"})
            return redirect("/appointments/?rescheduled=1")
        except Exception as e:
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return JsonResponse({"error": str(e)}, status=500)
            raise


@method_decorator([session_required,admin_or_politician_required], name='dispatch') 
class BulkRescheduleView(View):

    def post(self, request):
        try:
            data = json.loads(request.body)

            ids = data.get("ids", [])
            date = data.get("date")
            time = data.get("time")
            duration = data.get("duration")
            location = data.get("location")

            if not ids:
                return JsonResponse({"error": "No IDs provided"}, status=400)

            appointments = Appointment.objects.filter(id__in=ids)

            for appointment in appointments:

                # ✅ parse new date + time
                start_dt = dt.strptime(f"{date} {time}", "%Y-%m-%d %H:%M")
                start_dt = timezone.make_aware(start_dt)

                end_dt = start_dt + timedelta(minutes=int(duration))

                # ✅ update related schedule
                Schedule.objects.filter(
                    user=appointment.politician,
                    title=f"Appointment with {appointment.user.first_name}",
                    date=appointment.visit_date
                ).update(
                    date=date,
                    start_datetime=start_dt,
                    end_datetime=end_dt,
                )

                # ✅ update single appointment
                appointment.visit_date = date
                appointment.visit_time = time
                appointment.duration = duration
                if location:
                    appointment.location = location
                appointment.save()
                create_notification(
                    recipient=appointment.user,
                    sender=appointment.politician,
                    module="appointment",
                    title="Appointment rescheduled",
                    message=f"Your appointment was moved to {date} at {time}.",
                    action_url="/my-appointments/",
                    reference_type="appointment",
                    reference_id=appointment.id,
                )

            return JsonResponse({"status": "success"})
        except Exception as e:
            return JsonResponse({"error": str(e)}, status=500)
    

@method_decorator([session_required, admin_or_politician_required], name='dispatch') 
class BulkRejectView(View):

    def post(self, request):
        try:
            data = json.loads(request.body)
            ids = data.get("ids", [])

            if not ids:
                return JsonResponse({"error": "No IDs provided"}, status=400)

            appointments = Appointment.objects.filter(id__in=ids)

            for appointment in appointments:
                # ✅ delete related schedule
                Schedule.objects.filter(
                    user=appointment.politician,
                    title=f"Appointment with {appointment.user.first_name}",
                    date=appointment.visit_date
                ).delete()
                create_notification(
                    recipient=appointment.user,
                    sender=appointment.politician,
                    module="appointment",
                    title="Appointment rejected",
                    message=f"Your appointment request for {appointment.visit_date} was rejected.",
                    action_url="/my-appointments/",
                    reference_type="appointment",
                    reference_id=appointment.id,
                )

            # ✅ update status after cleanup
            appointments.update(status="rejected")

            return JsonResponse({"status": "success"})

        except Exception as e:
            return JsonResponse({"error": str(e)}, status=500)             

#------------------end of visitor management views----------------
# ------------------photographer views----------------

@method_decorator([session_required], name='dispatch')
class PhotographerDashboardView(View):
    template_name = "website/photographer_dashboard.html"

    def get(self, request):
        try:
            user = User.objects.get(id=request.session['user_id'])
            owner = effective_politician_for(user)
            page = request.GET.get('page', 1)

            # Photos uploaded by role
            if user.role == 'photographer':
                photos = PhotographerUpload.objects.filter(
                    photographer=user
                ).order_by('-created_at')

            elif user.role in ['media_personnel', 'politician', 'politician_staff']:
                photos = PhotographerUpload.objects.filter(
                    Q(photographer__politician=owner) | Q(photographer=owner)
                ).order_by('-created_at')

            else:
                photos = PhotographerUpload.objects.filter(
                    mobile=user.contact_no
                ).order_by('-created_at')

            # Pagination
            page_obj = Paginator(photos, 12).get_page(page)

            # Group photos by date
            grouped_photos = defaultdict(list)

            for photo in page_obj:
                date_key = photo.created_at.date()   # change field name if needed
                grouped_photos[date_key].append(photo)

            # Appointments
            appointments = []
            if owner and owner.role == "politician":
                appointments = Appointment.objects.filter(
                    politician=owner
                ).select_related('user').order_by('-visit_date')
            elif user.role == "user":
                appointments = Appointment.objects.filter(
                    user=user
                ).select_related('politician').order_by('-visit_date')

            return render(request, self.template_name, {
                'page_obj': page_obj,
                'grouped_photos': dict(grouped_photos),
                'appointments': appointments,
            })

        except Exception as e:
            import traceback
            traceback.print_exc()
            messages.error(request, "Please login to access photographer dashboard")
            return redirect('login')
        
    def post(self, request):
        try:
            user = User.objects.get(id=request.session['user_id'])
            images = request.FILES.getlist('image')
            mobile = request.POST.get('mobile', '')
            note = request.POST.get('note', '')

            for img in images:
                PhotographerUpload.objects.create(
                    photographer=user,
                    mobile=mobile,
                    image=img,
                    note=note,
                )

            return redirect(request.path)
        except User.DoesNotExist:
            messages.error(request, "Please login to access photographer dashboard")
            return redirect('login')

@method_decorator([session_required], name='dispatch')
class EditPhotographerUploadView(View):
    def post(self, request, pk):
        try:
            upload = PhotographerUpload.objects.get(id=pk)
            user = User.objects.get(id=request.session['user_id'])
            if upload.photographer == user:
                mobile = request.POST.get('mobile')
                note = request.POST.get('note')
                if mobile:
                    upload.mobile = mobile
                if note is not None:
                    upload.note = note
                if 'image' in request.FILES:
                    upload.image = request.FILES['image']
                upload.save()
                messages.success(request, "Image updated successfully.")
            else:
                messages.error(request, "Permission denied.")
        except PhotographerUpload.DoesNotExist:
            messages.error(request, "Image not found.")
        except User.DoesNotExist:
            messages.error(request, "Please login to access this feature.")
            return redirect('login')
        
        return redirect('photographer_dashboard')

@method_decorator([session_required], name='dispatch')
class DeletePhotographerUploadView(View):
    def post(self, request, pk):
        try:
            upload = PhotographerUpload.objects.get(id=pk)
            user = User.objects.get(id=request.session['user_id'])
            if upload.photographer == user:
                upload.delete()
                messages.success(request, "Image deleted successfully.")
            else:
                messages.error(request, "Permission denied.")
        except PhotographerUpload.DoesNotExist:
            messages.error(request, "Image not found.")
        except User.DoesNotExist:
            messages.error(request, "Please login to access this feature.")
            return redirect('login')
        
        return redirect('photographer_dashboard')

class LeaderProfileView(View):
    template_name = "website/leader_profile.html"

    def get(self, request, pk, *args, **kwargs):
        leader = get_object_or_404(User, id=pk)
        
        # Get posts and polls
        polls = Poll.objects.filter(
            post__user=leader,
            post__post_type='Public',
            is_active=True
        ).select_related('post', 'post__user')\
         .prefetch_related('options')\
         .order_by('-id')
         
        posts = Post.objects.filter(
            user=leader, 
            post_type='Public'
        ).exclude(id__in=polls.values_list('post__id')).select_related('user').prefetch_related('media_files').order_by('-created_at')

        def get_date(obj):
            return obj.created_at if hasattr(obj, "created_at") else obj.post.created_at
            
        combined = sorted(
            chain(posts, polls),
            key=get_date,
            reverse=True
        )
        
        page = request.GET.get('page', 1)
        paginator = Paginator(combined, 6)

        try:
            feed = paginator.page(page)
        except:
            feed = paginator.page(1)
            
        # Get reaction logic for current user
        user_id = request.session.get('user_id')
        is_following = False
        
        if user_id:
            try:
                current_user = User.objects.get(id=user_id)
                feed_post_ids = []
                for item in feed:
                    if hasattr(item, 'content_type'):  
                        feed_post_ids.append(item.id)
                    else:  
                        feed_post_ids.append(item.post.id)
                
                reactions = PostReaction.objects.filter(user_id=user_id, post_id__in=feed_post_ids).values_list('post_id', 'reaction')
                reaction_dict = dict(reactions)
                
                for item in feed:
                    if hasattr(item, 'content_type'):
                        item.user_reaction = reaction_dict.get(item.id)
                    else:
                        item.post.user_reaction = reaction_dict.get(item.post.id)
                        
                is_following = UserFollow.objects.filter(follower=current_user, following=leader).exists()
            except:
                pass
                
        followers_count = UserFollow.objects.filter(following=leader, follower__is_active=True).count()
        following_count = UserFollow.objects.filter(follower=leader, following__is_active=True).count()

        permanent_address = UserAddress.objects.filter(user=leader, address_type='permanent').first()
        temporary_address = UserAddress.objects.filter(user=leader, address_type='temporary').first()
        positions = PositionHeld.objects.filter(user=leader).order_by('-tenure')

        # Retrieve politician's agendas (Task model, type='agenda')
        agendas = Task.objects.filter(officer_incharge=leader, type='agenda').select_related('region').order_by('-created_at')
        agenda_count = agendas.count()
        developments = Task.objects.filter(officer_incharge=leader, type='development').select_related('region').order_by('-created_at')
        development_count = developments.count()

        # Retrieve and parse contact lists (mobiles, landlines, pa_contacts, emails)
        def clean_and_split(value, existing_list=None):
            if existing_list is None:
                existing_list = []
            if not value:
                return existing_list
            if isinstance(value, (list, tuple)):
                parts = value
            else:
                parts = str(value).replace(';', ',').split(',')
            
            for part in parts:
                part = str(part).strip()
                if part and part not in existing_list:
                    existing_list.append(part)
            return existing_list

        mobile_numbers = []
        clean_and_split(leader.contact_no, mobile_numbers)
        clean_and_split(leader.mobile_numbers_list, mobile_numbers)
        for um in UserMobile.objects.filter(user=leader):
            clean_and_split(um.mobile_number, mobile_numbers)

        landlines = []
        clean_and_split(leader.landline_numbers_list, landlines)
        for ul in UserLandline.objects.filter(user=leader):
            clean_and_split(ul.landline_number, landlines)

        pa_contacts = []
        clean_and_split(leader.pa_contact_no, pa_contacts)
        clean_and_split(leader.pa_contact_numbers_list, pa_contacts)

        emails = []
        clean_and_split(leader.email, emails)
        clean_and_split(leader.email_addresses, emails)
        for ue in UserEmail.objects.filter(user=leader):
            clean_and_split(ue.email, emails)

        # Retrieve and parse Personal Secretary details
        personal_secretary = UserPersonalSecretary.objects.filter(user=leader).first()
        ps_mobiles = []
        ps_landlines = []
        ps_emails = []
        if personal_secretary:
            clean_and_split(personal_secretary.mobile_number, ps_mobiles)
            clean_and_split(personal_secretary.landline_number, ps_landlines)
            clean_and_split(personal_secretary.email, ps_emails)

        return render(request, self.template_name, {
            "leader": leader,
            "feed": feed,
            "followers_count": followers_count,
            "following_count": following_count,
            "is_following": is_following,
            "address": permanent_address,
            "permanent_address": permanent_address,
            "temporary_address": temporary_address,
            "positions": positions,
            "agendas": agendas,
            "agenda_count": agenda_count,
            "developments": developments,
            "development_count": development_count,
            "mobile_numbers": mobile_numbers,
            "landlines": landlines,
            "pa_contacts": pa_contacts,
            "emails": emails,
            "personal_secretary": personal_secretary,
            "ps_mobiles": ps_mobiles,
            "ps_landlines": ps_landlines,
            "ps_emails": ps_emails,
        })

class SendOtpView(View):
    def get(self, request, *args, **kwargs):
        email = request.GET.get('email')
        contact_no = request.GET.get('contact_no')
        
        user = None
        if email:
            user = User.objects.filter(email=email).first()
        elif contact_no:
            user = User.objects.filter(contact_no=contact_no).first()
            
        if user:
            # Here we would integrate an SMS/Email gateway to actually send the OTP.
            # For now, simulate success so the frontend flow can continue.
            return JsonResponse({'status': 'success', 'user_id': user.id})
        else:
            return JsonResponse({'status': 'error', 'message': 'Account not found'}, status=404)

class ChangePasswordView(View):
    def post(self, request, *args, **kwargs):
        user_id = request.POST.get('user_id')
        new_password = request.POST.get('new_password')
        
        if not user_id or not new_password:
            return JsonResponse({'status': 'error', 'message': 'Missing user_id or new_password'}, status=400)
            
        try:
            user = User.objects.get(id=user_id)
            user.password = new_password
            user.save()
            return JsonResponse({'status': 'success', 'message': 'Password updated successfully'})
        except User.DoesNotExist:
            return JsonResponse({'status': 'error', 'message': 'User not found'}, status=404)
class VisitorHistoryAPI(View):
    def get(self, request):
        mobile = request.GET.get('mobile')
        if not mobile:
            return JsonResponse({'error': 'mobile is required'}, status=400)
            
        current_user = User.objects.get(id=request.session['user_id'])
        
        visits = AppointmentVisitor.objects.filter(
            mobile=mobile,
            appointment__status='approved'
        ).select_related('appointment').order_by('-appointment__visit_date')
        
        if current_user.role in ['politician', 'politician_staff']:
            owner = effective_politician_for(current_user)
            visits = visits.filter(appointment__politician=owner)
            
        data = []
        for v in visits:
            data.append({
                'visit_date': v.appointment.visit_date.strftime("%d-%m-%Y") if v.appointment.visit_date else (v.appointment.requested_visit_date.strftime("%d-%m-%Y") if v.appointment.requested_visit_date else ""),
                'visit_time': v.appointment.visit_time.strftime("%H:%M") if v.appointment.visit_time else "",
                'location': v.appointment.location or "-",
                'purpose': v.appointment.purpose or "-"
            })
            
        return JsonResponse(data, safe=False)


import csv
import codecs
import datetime

def parse_date(date_str):
    if not date_str:
        return None
    date_str = date_str.strip()
    if date_str.startswith('--'):
        # Google missing year format, e.g. --12-31. Convert to 1900-12-31.
        date_str = "1900-" + date_str[2:]
        
    for fmt in ('%Y-%m-%d', '%m/%d/%Y', '%d/%m/%Y', '%d-%m-%Y', '%Y/%m/%d', '%b %d, %Y'):
        try:
            return datetime.datetime.strptime(date_str, fmt).date()
        except ValueError:
            pass
    return None

