let activeProfileId = null;

function openProfileModal() {
    document.getElementById('profileModal').classList.remove('hidden');
}

function closeProfileModal() {
    document.getElementById('profileModal').classList.add('hidden');
}

function profileValue(id) {
    return document.getElementById(id).value.trim();
}

function setProfileField(id, value) {
    document.getElementById(id).value = value ?? '';
}

function setProfileSavedState(profile) {
    const badge = document.getElementById('linkedinProfileBadge');
    const openButton = document.getElementById('openProfileBtn');
    activeProfileId = profile.profile_id;
    badge.textContent = 'Saved';
    badge.className = 'status-badge connected';
    openButton.textContent = 'Edit Profile';
}

function populateProfileForm(profile) {
    setProfileField('profileFullName', profile.full_name);
    setProfileField('profileHeadline', profile.headline);
    setProfileField('profileCurrentRole', profile.current_role);
    setProfileField('profileCompany', profile.company);
    setProfileField('profileExperienceYears', profile.experience_years);
    setProfileField('profileSkills', (profile.skills || []).join(', '));
    setProfileField('profileTopics', (profile.topics || []).join(', '));
    setProfileField('profileLocation', profile.location);
    setProfileField('profileAbout', profile.about);
    setProfileField('profileTargetRole', profile.target_role);
    setProfileField('profileGoal', profile.linkedin_goal);
    setProfileField('profileTargetAudience', profile.target_audience);
}

async function loadLinkedInProfile() {
    try {
        const response = await fetch('/api/linkedin-profile');
        if (!response.ok) return;
        const result = await response.json();
        if (result.profile) {
            populateProfileForm(result.profile);
            setProfileSavedState(result.profile);
        }
    } catch (error) {
        console.warn('Could not load LinkedIn profile:', error);
    }
}

async function saveLinkedInProfile(event) {
    event.preventDefault();

    const saveBtn = document.getElementById('saveProfileBtn');
    const skills = profileValue('profileSkills')
        .split(',')
        .map(skill => skill.trim())
        .filter(Boolean);
    const topics = profileValue('profileTopics')
        .split(',')
        .map(topic => topic.trim())
        .filter(Boolean);
    const experience = profileValue('profileExperienceYears');

    const payload = {
        full_name: profileValue('profileFullName') || null,
        headline: profileValue('profileHeadline') || null,
        current_role: profileValue('profileCurrentRole') || null,
        company: profileValue('profileCompany') || null,
        experience_years: experience ? Number(experience) : null,
        skills,
        topics,
        location: profileValue('profileLocation') || null,
        about: profileValue('profileAbout') || null,
        target_role: profileValue('profileTargetRole') || null,
        linkedin_goal: profileValue('profileGoal') || null,
        target_audience: profileValue('profileTargetAudience') || null
    };

    saveBtn.disabled = true;
    saveBtn.textContent = 'Saving...';

    try {
        const response = await fetch(
            activeProfileId ? `/api/linkedin-profile/${activeProfileId}` : '/api/linkedin-profile',
            {
            method: activeProfileId ? 'PUT' : 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
            }
        );
        const result = await response.json();

        if (!response.ok) {
            throw new Error(result.detail || 'Could not save the profile.');
        }

        activeProfileId = result.profile_id;
        setProfileSavedState({ profile_id: activeProfileId });
        closeProfileModal();
    } catch (error) {
        alert(error.message || 'Network error while saving the profile.');
    } finally {
        saveBtn.disabled = false;
        saveBtn.textContent = 'Save Profile';
    }
}

document.addEventListener('DOMContentLoaded', loadLinkedInProfile);
