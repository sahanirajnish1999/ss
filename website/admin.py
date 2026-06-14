from django.contrib import admin
from .models import *

@admin.register(User)
class UserAdmin(admin.ModelAdmin):
    list_display = ('id', 'role', 'contact_no', 'password' ,'first_name', 'last_name')
    search_fields = ('username', 'email', 'first_name', 'last_name')
    filter = ('role',) 

admin.site.register(Category)
admin.site.register(Schedule)
admin.site.register(Wishgroup)
admin.site.register(Birthday)
admin.site.register(BirthdaySchedule)
admin.site.register(Post)
admin.site.register(PostReaction)
admin.site.register(Poll)
admin.site.register(PollOption) 
admin.site.register(PollVote)
admin.site.register(Task)
admin.site.register(SuggestionReply)
admin.site.register(PhotographerUpload)
admin.site.register(AppointmentVisitor)
admin.site.register(Appointment)
admin.site.register(task_attachments)
admin.site.register(Notification)