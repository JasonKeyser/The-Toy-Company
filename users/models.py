from django.db import models
from django.contrib.auth.models import User
from PIL import Image

class Profile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    profile_picture = models.ImageField(default='default.jpg', upload_to='profile_pics')
    has_seen_tutorial = models.BooleanField(default=False)
    is_guest = models.BooleanField(default=False)


    def __str__(self):
        return f'{self.user.username} Profile'

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)

        img = Image.open(self.profile_picture.path)
        if img.height > 300 or img.width > 300:
            output_size = (300, 300)
            img.thumbnail(output_size)
            img.save(self.profile_picture.path)
    @property
    def is_playing_current_game(self):
        from game.models import Player
        from datetime import datetime, timezone, timedelta
        now = datetime.now(timezone.utc)
        last_24_hours = now - timedelta(hours=24)
        player = Player.objects.filter(user=self.user, status="still_playing", turn_number__gte=2, created_date__gte=last_24_hours).order_by("-id").first()

        if player is None:
            return False
        return True
