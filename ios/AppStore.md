# App Store listing (draft)

Text to paste into App Store Connect. Limits are Apple's: name 30 characters, subtitle 30,
promotional text 170, keywords 100.

The project is at version 1.6.0, build 4, with controller bundle 1.6.0 inside; it has not been sent to
Apple. The App Store has 1.5.0, build 3, and the texts below are for that one.

## Name

    DMXPi

If it is taken: `DMXPi Light Control`.

## Subtitle

    DMX & Art-Net light controller

## Category

Primary: Utilities. Secondary: Music.

## Promotional text

    Run a small rig of DMX lights from your phone over Bluetooth. No lighting desk, no laptop, and no Wi-Fi needed.

## Description

    DMXPi is the remote for a DMXPi light controller: a Raspberry Pi with a USB DMX adapter that you build yourself from the free, open source project.

    Plug the controller in, open the app, and pick a colour or a scene. The app finds the controller over Bluetooth, so it works in a hall, a field, or anywhere the network is not yours.

    WHAT YOU CAN DO
    • Set a colour for every light, or each light on its own, with red, green, blue, lime, amber and UV
    • Play 50 built-in scenes, from soft ambient washes to party chases and spooky looks, add more from the scene library, or build your own
    • Let the lights follow the music with a small USB microphone, a MIDI clock, or a tempo you tap
    • Play the lights from a MIDI keyboard, and map its knobs to brightness and energy
    • String scenes into shows, start them on a schedule or at sunset, and fire cues from a button or a MIDI note
    • Group lights, give each scene its own colours, and save your favourites
    • Fire a fog machine on demand, on a timer, or when a scene calls for it
    • Choose your lights from a library of hundreds of fixtures, and mix different kinds in one rig
    • Grow past one cable: lead Art-Net nodes and other DMXPi controllers as one rig
    • Safety switches that keep UV off and rule out fast flashing
    • Put the controller on Wi-Fi, rename it, and lock it with a PIN
    • Keep the controller up to date: the app installs new controller software over Bluetooth

    NO CONTROLLER YET?
    Tap "Try it without a controller" to explore the whole app with a pretend rig.

    WHAT YOU NEED
    • A Raspberry Pi 3 Model B and an Enttec Open DMX USB adapter
    • The free DMXPi software, with instructions, at wtfisthismat.com/dmxpi
    • DMX lights. Colour-mixing fixtures work best; moving heads get simple movement, and lasers are not supported.

    DMXPi collects no data. There are no accounts, no ads and no tracking.

    Some scenes flash or strobe. If you or anyone nearby is sensitive to flashing light, switch on "No fast flashing" in Setup, or avoid the strobe control and the faster party scenes.

    DMXPi is an independent project. It is not affiliated with or endorsed by Raspberry Pi Ltd or Enttec.

## What's new (version 1.5.0)

Everything since 1.0.

    A big update: DMXPi goes from a remote for colours and scenes to something you can run a night with.

    LIVE
    • A new Live screen with only what you need mid-show: Blackout, Flash, Hit, next scene, tap tempo and fog, with the scene, the tempo and the lights always in view
    • Add up to 12 buttons of your own for scenes, shows, quick looks and fog
    • Favourites, one tap away

    SCENES
    • 50 built-in scenes, up from 27, with many new ones that hit on the beat or react to the sound
    • Build scenes from layers of patterns, or write a formula for full control, and give a scene sliders of its own
    • Share a scene as text and import one from someone else
    • Groups of lights, and each scene with its own colours

    MUSIC
    • Steadier tempo tracking that keeps counting through quiet passages
    • Pulse, Dynamics and Kick sliders set how hard the lights follow the beat, the loudness and the bass drum
    • ½× and 2× to follow at half or double time
    • Shuffle changes scene on four-bar blocks, in time with the music
    • Follow a MIDI clock, play the lights from a MIDI keyboard, and map its knobs

    SHOWS
    • String scenes into shows
    • Start things on a schedule or at sunset, or from a MIDI note

    YOUR RIG
    • Lead Art-Net nodes and other DMXPi controllers as one rig
    • Simple movement for moving heads, and on/off devices
    • Safety switches that keep UV off and rule out fast flashing
    • A monitor showing exactly what is sent to the lights

    CONNECTION
    • Uses your network when the controller is on it, for a faster link, and Bluetooth when it is not, switching by itself

## Keywords

    artnet,raspberry pi,midi,dmx512,lighting,stage,par can,led,dj lights,strobe,fog,fixture,console,show

## URLs

- Support: https://github.com/mnantel/dmxpi
- Marketing: https://wtfisthismat.com/dmxpi/
- Privacy policy: https://wtfisthismat.com/dmxpi/privacy.html

## App privacy

Data collection: **No, we do not collect data from this app.**

## Age rating

Answer "None" to every content question. Expected rating: 4+.

## Price

Free, all countries.

## Notes for the reviewer (App Review Information)

    This app controls a hardware accessory: a Raspberry Pi based DMX stage lighting controller that the user builds from our open source project (https://github.com/mnantel/dmxpi). It talks to the controller over Bluetooth LE.

    TO REVIEW WITHOUT THE HARDWARE: on the first screen ("Looking for controllers…"), tap "Try it without a controller". This opens a built-in demo with four pretend lights, a fog machine and a microphone. Colours, brightness, scenes, the fixture and scene libraries, fog and Wi-Fi setup all respond. A card at the top labels it as a demo, with an Exit button.

    A video of the app driving real lights: <ADD LINK>

    The app reaches the controller over Bluetooth LE, and over the local network when both are on one (it asks for local network access for this, and finds the controller by Bonjour). It switches between the two by itself.

    Why this is an app and not a website: it uses Core Bluetooth to find and control the controller with no network at all, sets up the controller's Wi-Fi, and delivers controller software updates over Bluetooth.

    About updates: the app carries a signed software package for the controller (a separate device) and can send it over Bluetooth. This updates the accessory only. The app does not download or run any code that changes the app itself.

    No sign-in is needed and no data is collected.

Sign-in required: No. Contact details: yours.

## Still to do before submitting

- [ ] Film a short video of the app with real lights; put its link in the reviewer notes
- [x] Screenshots: iPhone 6.9-inch (1320 x 2868), six in `ios/screenshots`, taken from version 1.5.0 in the simulator
- [ ] Archive and upload from Xcode, test through TestFlight on a real phone
