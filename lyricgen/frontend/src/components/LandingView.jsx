import { useEffect, useRef, useState } from "react";
import { pages } from "../publicSite/catalog";
import { entryAttribution } from "../publicSite/attribution";
import BrandLockup from "./BrandLockup";

import "./Landing.css";

const API = import.meta.env.VITE_API_URL || "";
const SALES_EMAIL = "tomas@genly.pro";

// Lyric videos hechos con Genly. Las imágenes son fotogramas reales (con la
// letra en pantalla). No se enlaza ni se nombra dónde están publicados.
const HERO_CLIP = { src: "/landing/hero/estilos-genly.mp4", poster: "/landing/hero/estilos-genly.jpg" };
const WORK = [
  [
    { id: "illya-kuryaki-jugo", artist: "Illya Kuryaki and the Valderramas", title: "Jugo" },
    { id: "enanitos-verdes-salpicandonos", artist: "Enanitos Verdes", title: "Salpicandonos" },
    { id: "abuelos-de-la-nada-mil-horas", artist: "Los Abuelos de la Nada", title: "Mil Horas" },
    { id: "luciano-pereyra-princesa", artist: "Luciano Pereyra", title: "Princesa" },
    { id: "coti-te-quise-tanto", artist: "Coti", title: "Te Quise Tanto" },
    { id: "rodrigo-la-chica-del-ascensor", artist: "Rodrigo", title: "La Chica Del Ascensor" },
  ],
  [
    { id: "mercedes-sosa-dejame-que-me-vaya", artist: "Mercedes Sosa", title: "Déjame Que Me Vaya" },
    { id: "viejas-locas-que-vas-a-hacer", artist: "Viejas Locas", title: "¿Qué Vas A Hacer Tan Sola Hoy?" },
    { id: "seru-giran-llorando-en-el-espejo", artist: "Serú Girán", title: "Llorando En El Espejo" },
    { id: "axel-ella", artist: "Axel", title: "Ella" },
    { id: "charly-garcia-tango", artist: "Charly García", title: "Tango" },
    { id: "diego-torres-el-mundo-sigue-igual", artist: "Diego Torres", title: "El Mundo Sigue Igual" },
  ],
];
// Art tracks: la imagen ya trae su propio título, así que el pie va debajo.
const ART_TRACKS = [
  { id: "mon-laferte-nina", artist: "Mon Laferte", title: "Niña" },
  { id: "los-bunkers-coma", artist: "Los Bunkers", title: "Coma" },
  { id: "kudai-dejame-gritar", artist: "Kudai", title: "Déjame Gritar" },
  { id: "tiro-de-gracia-melaza", artist: "Tiro de Gracia", title: "Melaza" },
];
// Mismo orden y capturas que /sellos. Las capturas no muestran artistas.
const LOOK_KEYS = ["arco", "recorte", "perspectiva", "bloque", "romantico", "diptico", "duotono", "golpe", "cosmico", "cine"];

export const COPY = {
  es: {
    metaTitle: "Genly — Hacé el lyric video de tu canción",
    metaDescription: "Subís el audio y Genly transcribe la letra, la sincroniza y te propone una estética. Revisás todo antes de generar y te llevás el video, un vertical y la miniatura.",
    skip: "Saltar al contenido",
    navLabel: "Navegación principal",
    languageLabel: "Idioma",
    navWork: "Videos",
    navLooks: "Estilos",
    navWorkflow: "Cómo funciona",
    navArtists: "Para artistas",
    navLabels: "Para sellos",
    navFaq: "Preguntas",
    login: "Ingresar",
    dashboard: "Ir al workspace",
    navCta: "Empezar gratis",
    menuOpen: "Abrir navegación",
    menuClose: "Cerrar navegación",
    heroEyebrow: "Para artistas independientes y sellos",
    heroTitle: "Hacé el lyric video de tu canción.",
    heroBody: "Subís el audio, Genly escribe y sincroniza la letra, y vos elegís cómo se ve. Revisás todo antes de generar y te llevás el video, un vertical para redes y la miniatura.",
    primaryCta: "Empezar gratis",
    secondaryCta: "Soy un sello",
    heroNote: "Sin tarjeta · MP3 o WAV · hasta cinco canciones por vez",
    pathsEyebrow: "Dos formas de trabajar",
    pathsTitle: "Lo hacés vos o lo hacemos nosotros",
    paths: [
      { name: "Genly Platform", tag: "Para artistas y sellos", title: "Lo hacés vos", body: "Subís las canciones, corregís la letra y elegís la estética. Genly arma los videos.", points: ["Video, vertical y miniatura de cada canción", "Hasta cinco canciones por vez", "Para sellos: un workspace con todo tu equipo"], cta: "Empezar gratis", labelsLink: "¿Sos un sello? Te armamos el workspace del equipo" },
      { name: "Genly Studio", tag: "Para sellos", title: "Lo hacemos nosotros", body: "Nos mandás las canciones y te devolvemos los videos listos para subir, con la letra revisada palabra por palabra.", points: ["Muestra gratis de 30 segundos", "Una sola persona para todo el lote", "Canvas de Spotify en el piloto. También ofrecemos art tracks y entrega en ProRes.", "Precio según volumen"], cta: "Pedir mi muestra gratis", footNote: "Sin compromiso de seguir.", pricingLink: "Ver precios para sellos" },
    ],
    pathsNote: "Se pueden combinar: usás Platform para el día a día y nos pasás los lotes grandes a Studio.",
    proof: ["Producimos para un sello multinacional en Chile y Argentina. Hicimos lyric videos de ", "Charly García, Mercedes Sosa, Enanitos Verdes", " y muchos artistas más."],
    featureTag: "Hecho con Genly",
    featureTitle: ["Estilos nuevos", "Arco, Recorte, Perspectiva y más"],
    featureMeta: "Lyric videos · Fragmentos",
    featureAlt: "Fragmentos de lyric videos con ocho estilos de letra distintos.",
    workEyebrow: "Nuestro trabajo",
    workTitle: "Algunos lyric videos que hicimos.",
    workBody: "Para catálogos de rock nacional, folklore, pop y cuarteto. Cada canción con su estética y la letra revisada línea por línea.",
    pause: "Pausar",
    resume: "Reanudar",
    artTitle: "Y también art tracks",
    whyEyebrow: "Para qué sirve",
    whyTitle: "Por qué un lyric video",
    why: [
      { title: "Más ingresos en YouTube", body: "Cada lyric video oficial monetiza con anuncios y Content ID." },
      { title: "Te encuentran por la letra", body: "Mucha gente busca canciones por un pedazo de la letra. Con el video, tu canción aparece." },
      { title: "Contenido para redes", body: "El vertical sale del mismo video, listo para Reels, TikTok y Shorts." },
    ],
    looksEyebrow: "Estilos de letra",
    looksTitle: "Un estilo de letra para cada canción.",
    looksBody: "Cambian la tipografía, el color y la forma en que entra cada palabra. Tocá uno para verlo.",
    looksNote: "Capturas de videos recientes.",
    looksGroup: "Estilos de letra",
    looks: { arco: "Arco", recorte: "Recorte", perspectiva: "Perspectiva 3D", bloque: "Bloque", romantico: "Romántico", diptico: "Díptico", duotono: "Duotono", golpe: "Golpe", cosmico: "Cósmico", cine: "Cine" },
    lookAlt: "Estilo de letra {name}",
    directionEyebrow: "Dirección visual",
    directionTitle: "El fondo también lo elegís vos.",
    directionBody: "Hay tres formas de arrancar y 15 conceptos visuales para combinar con movimiento, paleta y efectos. No son plantillas cerradas, así que cada combinación da una imagen distinta.",
    modes: [
      { title: "Auto", body: "Elegís lo principal y Genly arma una primera propuesta." },
      { title: "Inspirado en la letra", body: "Lo que dice la canción define qué aparece en pantalla." },
      { title: "Mi prompt", body: "Describís la escena y decidís si Genly la respeta tal cual o la completa." },
    ],
    scenesNote: "Si querés, la canción se puede dividir en escenas que mantienen la misma estética. Eso usa créditos extra.",
    workflowEyebrow: "Cómo funciona",
    workflowTitle: "De la canción al video, en cuatro pasos",
    workflow: [
      { title: "Subí la canción", body: "Uno o hasta cinco archivos MP3 o WAV en el mismo lote." },
      { title: "Revisá la letra", body: "Genly la transcribe y la sincroniza. Corregís texto y tiempos en el editor." },
      { title: "Elegí la estética", body: "Concepto, movimiento, paleta, efectos, tipografía y animación de la letra." },
      { title: "Generá y descargá", body: "Revisás el resultado y te llevás el video, el vertical y la miniatura." },
    ],
    outputsEyebrow: "Qué te llevás",
    outputsTitle: "Tres archivos por cada canción",
    outputs: [
      { title: "Lyric video", meta: "16:9 · MP4 Full HD", body: "La canción entera con la letra sincronizada. El video principal para YouTube." },
      { title: "Vertical", meta: "9:16 · MP4 · 30 s", body: "Un fragmento para Reels, Shorts o TikTok." },
      { title: "Miniatura", meta: "16:9 · JPG 1280×720", body: "La portada del video, con la misma estética." },
    ],
    proNote: "Las cuentas habilitadas también pueden descargar ProRes para entregas broadcast.",
    labelsEyebrow: "Para sellos",
    labelsTitle: "¿Tenés un sello? Contanos qué necesitás.",
    labelsBody: "Te ayudamos a elegir entre Platform, Studio o una mezcla de los dos. Si querés ver cómo queda con tu música, arrancamos con una muestra gratis de 30 segundos.",
    labelsPoints: ["Genly Platform: un workspace para tu equipo, planes mensuales, la línea ℗ del sello y API", "Genly Studio: producimos y revisamos todo, con precio según volumen", "Muestra gratis de 30 segundos, una por sello"],
    formName: "Tu nombre",
    formCompany: "Sello o empresa",
    formEmail: "Email",
    formVolume: "Canciones por mes",
    volumeOptions: ["1 a 5", "6 a 25", "Más de 25"],
    formMessage: "¿Qué tienen en camino? (opcional)",
    formMode: "¿Cómo querés trabajar?",
    modeOptions: { team: "Genly Platform: lo hace mi equipo", managed: "Genly Studio: que lo hagan ustedes", both: "Las dos, o todavía no sé" },
    formSubmit: { team: "Quiero el workspace para mi equipo", managed: "Pedir mi muestra gratis", both: "Quiero que me contacten" },
    formSending: "Enviando…",
    formSent: "Listo, nos llegó. Te escribimos por mail.",
    formError: "No pudimos enviarlo desde acá. Te abrimos el correo con el mensaje armado.",
    faqEyebrow: "Preguntas",
    faqTitle: "Lo que más nos preguntan",
    faqs: [
      { q: "¿Sirve si soy artista independiente?", a: "Sí. Creás tu cuenta gratis, sin tarjeta, y lo hacés vos desde Genly Platform. Si preferís que lo hagamos nosotros, escribinos." },
      { q: "¿Qué diferencia hay entre Platform y Studio?", a: "En Platform el trabajo lo hacés vos, o tu equipo, desde la app. En Studio te lo hacemos nosotros: producimos, revisamos la letra y te entregamos los archivos listos. Se pueden combinar." },
      { q: "¿Son plantillas de lyric video?", a: "No. El fondo sale de lo que elegís: concepto, movimiento, paleta y efectos. Si preferís, también podés subir un fondo propio." },
      { q: "¿Puedo corregir la letra y los tiempos?", a: "Sí. Antes de generar editás el texto, movés los tiempos en la línea de tiempo, dividís o unís líneas y lo ves sincronizado en el preview." },
      { q: "¿Qué puedo cambiar del estilo?", a: "El modo, el género, el concepto visual, el movimiento, la paleta y tus propios colores, los efectos, y la tipografía, el tamaño, el contraste y la animación de la letra." },
      { q: "¿Qué me llevo por cada canción?", a: "Un lyric video Full HD 16:9, un vertical de 30 segundos y una miniatura JPG. El piloto de Genly Studio incluye también un Canvas de Spotify por canción. Si necesitás un art track o entrega en ProRes, podés pedirlos en la consulta." },
      { q: "¿Puedo hacer un video con varias escenas?", a: "Sí. El modo multiescena divide la canción en partes con una estética en común, y podés rehacer una escena sin tocar las demás. Usa créditos extra." },
      { q: "¿Puedo trabajar varias canciones juntas?", a: "Sí. Podés subir hasta cinco archivos MP3 o WAV en un mismo lote y ajustar cada canción por separado." },
    ],
    finalTitle: "Probalo con tu próxima canción.",
    finalBody: "Subís el audio, elegís el estilo y revisás todo antes de generar.",
    finalLabels: "¿Sos un sello? Pedí tu muestra gratis",
    finalCta: "Empezar gratis",
    footerLine: "Lyric videos para artistas y sellos.",
    footerStatus: "Estado del servicio",
    footerNote: "Las imágenes de la sección de videos son fotogramas de lyric videos hechos con Genly.",
  },
  en: {
    metaTitle: "Genly — Make the lyric video for your song",
    metaDescription: "Upload the audio and Genly transcribes the lyrics, syncs them and suggests a look. You review everything before generating and get the video, a vertical edit and the thumbnail.",
    skip: "Skip to content",
    navLabel: "Primary navigation",
    languageLabel: "Language",
    navWork: "Videos",
    navLooks: "Styles",
    navWorkflow: "How it works",
    navArtists: "For artists",
    navLabels: "For labels",
    navFaq: "Questions",
    login: "Sign in",
    dashboard: "Open workspace",
    navCta: "Start free",
    menuOpen: "Open navigation",
    menuClose: "Close navigation",
    heroEyebrow: "For independent artists and labels",
    heroTitle: "Make the lyric video for your song.",
    heroBody: "Upload the audio, Genly writes and syncs the lyrics, and you choose how it looks. You review everything before generating and get the video, a vertical edit for social and the thumbnail.",
    primaryCta: "Start free",
    secondaryCta: "I run a label",
    heroNote: "No card needed · MP3 or WAV · up to five songs at a time",
    pathsEyebrow: "Two ways to work",
    pathsTitle: "You make it, or we make it for you",
    paths: [
      { name: "Genly Platform", tag: "For artists and labels", title: "You make it", body: "Upload the songs, fix the lyrics and pick the look. Genly puts the videos together.", points: ["Video, vertical edit and thumbnail for every song", "Up to five songs at a time", "For labels: one workspace for your whole team"], cta: "Start free", labelsLink: "Run a label? We’ll set up your team workspace" },
      { name: "Genly Studio", tag: "For labels", title: "We make it for you", body: "Send us the songs and we send back the videos ready to upload, with the lyrics checked word by word.", points: ["Free 30-second sample", "One person handles the whole batch", "Spotify Canvas in the pilot. Art tracks and ProRes delivery are also available.", "Pricing based on volume"], cta: "Get my free sample", footNote: "No commitment to continue.", pricingLink: "See label pricing" },
    ],
    pathsNote: "You can combine them: use Platform day to day and send the big batches to Studio.",
    proof: ["We produce for a multinational label in Chile and Argentina. We’ve made lyric videos for ", "Charly García, Mercedes Sosa, Enanitos Verdes", " and many more artists."],
    featureTag: "Made with Genly",
    featureTitle: ["New styles:", "Arc, Cut-out, Perspective and more"],
    featureMeta: "Lyric videos · Excerpts",
    featureAlt: "Excerpts from lyric videos in eight different lyric styles.",
    workEyebrow: "Our work",
    workTitle: "A few lyric videos we’ve made.",
    workBody: "For catalogs of Argentine rock, folk, pop and cuarteto. Each song with its own look and the lyrics checked line by line.",
    pause: "Pause",
    resume: "Resume",
    artTitle: "And art tracks too",
    whyEyebrow: "What it’s for",
    whyTitle: "Why a lyric video",
    why: [
      { title: "More revenue on YouTube", body: "Every official lyric video earns from ads and Content ID." },
      { title: "People find you by the lyrics", body: "Lots of people search for songs by a line of the lyrics. With the video, your song shows up." },
      { title: "Content for social", body: "The vertical edit comes from the same video, ready for Reels, TikTok and Shorts." },
    ],
    looksEyebrow: "Lyric styles",
    looksTitle: "A lyric style for every song.",
    looksBody: "They change the typeface, the color and how each word comes in. Tap one to see it.",
    looksNote: "Stills from recent videos.",
    looksGroup: "Lyric styles",
    looks: { arco: "Arc", recorte: "Cut-out", perspectiva: "3D Perspective", bloque: "Block", romantico: "Romantic", diptico: "Diptych", duotono: "Duotone", golpe: "Punch", cosmico: "Cosmic", cine: "Cinema" },
    lookAlt: "{name} lyric style",
    directionEyebrow: "Visual direction",
    directionTitle: "You pick the background too.",
    directionBody: "There are three ways to start and 15 visual concepts to combine with motion, palette and effects. They aren’t closed templates, so every combination gives you a different image.",
    modes: [
      { title: "Auto", body: "You choose the basics and Genly puts together a first proposal." },
      { title: "Inspired by the lyrics", body: "What the song says decides what shows up on screen." },
      { title: "My prompt", body: "You describe the scene and decide whether Genly follows it as is or fills it in." },
    ],
    scenesNote: "If you want, the song can be split into scenes that share the same look. That uses extra credits.",
    workflowEyebrow: "How it works",
    workflowTitle: "From song to video in four steps",
    workflow: [
      { title: "Upload the song", body: "One or up to five MP3 or WAV files in the same batch." },
      { title: "Check the lyrics", body: "Genly transcribes and syncs them. You fix text and timing in the editor." },
      { title: "Pick the look", body: "Concept, motion, palette, effects, typeface and lyric animation." },
      { title: "Generate and download", body: "You review the result and get the video, the vertical edit and the thumbnail." },
    ],
    outputsEyebrow: "What you get",
    outputsTitle: "Three files for every song",
    outputs: [
      { title: "Lyric video", meta: "16:9 · Full HD MP4", body: "The full song with synced lyrics. Your main video for YouTube." },
      { title: "Vertical", meta: "9:16 · MP4 · 30 s", body: "An excerpt for Reels, Shorts or TikTok." },
      { title: "Thumbnail", meta: "16:9 · JPG 1280×720", body: "The video’s cover image, in the same style." },
    ],
    proNote: "Enabled accounts can also download ProRes for broadcast delivery.",
    labelsEyebrow: "For labels",
    labelsTitle: "Run a label? Tell us what you need.",
    labelsBody: "We’ll help you choose between Platform, Studio or a mix of both. If you want to see how it looks with your music, we start with a free 30-second sample.",
    labelsPoints: ["Genly Platform: a workspace for your team, monthly plans, your label’s ℗ line and an API", "Genly Studio: we produce and check everything, priced on volume", "Free 30-second sample, one per label"],
    formName: "Your name",
    formCompany: "Label or company",
    formEmail: "Email",
    formVolume: "Songs per month",
    volumeOptions: ["1 to 5", "6 to 25", "More than 25"],
    formMessage: "What do you have coming up? (optional)",
    formMode: "How would you like to work?",
    modeOptions: { team: "Genly Platform: my team does it", managed: "Genly Studio: you do it", both: "Both, or not sure yet" },
    formSubmit: { team: "I want a workspace for my team", managed: "Get my free sample", both: "Get in touch with me" },
    formSending: "Sending…",
    formSent: "Got it. We’ll email you.",
    formError: "We couldn’t send it from here. We opened your email with the message ready.",
    faqEyebrow: "Questions",
    faqTitle: "What people usually ask us",
    faqs: [
      { q: "Does it work for independent artists?", a: "Yes. Create a free account, no card needed, and make it yourself in Genly Platform. If you’d rather we make it, write to us." },
      { q: "What’s the difference between Platform and Studio?", a: "In Platform you, or your team, do the work in the app. In Studio we do it for you: we produce, check the lyrics and deliver the finished files. You can combine both." },
      { q: "Are these lyric video templates?", a: "No. The background comes from what you pick: concept, motion, palette and effects. You can also upload your own background." },
      { q: "Can I fix the lyrics and timing?", a: "Yes. Before generating you edit the text, move timing on the timeline, split or merge lines and watch it synced in the preview." },
      { q: "What can I change about the style?", a: "The mode, genre, visual concept, motion, palette and your own colors, effects, and the lyrics’ typeface, size, contrast and animation." },
      { q: "What do I get for each song?", a: "A Full HD 16:9 lyric video, a 30-second vertical edit and a JPG thumbnail. The Genly Studio pilot also includes a Spotify Canvas for each song. If you need an art track or ProRes delivery, you can request them in your inquiry." },
      { q: "Can I make a video with several scenes?", a: "Yes. Multi-scene splits the song into parts that share a look, and you can redo one scene without touching the rest. It uses extra credits." },
      { q: "Can I work on several songs at once?", a: "Yes. You can upload up to five MP3 or WAV files in one batch and adjust each song separately." },
    ],
    finalTitle: "Try it with your next song.",
    finalBody: "Upload the audio, pick a style and review everything before generating.",
    finalLabels: "Run a label? Get your free sample",
    finalCta: "Start free",
    footerLine: "Lyric videos for artists and labels.",
    footerStatus: "Service status",
    footerNote: "Images in the videos section are stills from lyric videos made with Genly.",
  },
  pt: {
    metaTitle: "Genly — Faça o lyric video da sua música",
    metaDescription: "Você envia o áudio e o Genly transcreve a letra, sincroniza e sugere uma estética. Você revisa tudo antes de gerar e leva o vídeo, um vertical e a thumbnail.",
    skip: "Pular para o conteúdo",
    navLabel: "Navegação principal",
    languageLabel: "Idioma",
    navWork: "Vídeos",
    navLooks: "Estilos",
    navWorkflow: "Como funciona",
    navArtists: "Para artistas",
    navLabels: "Para gravadoras",
    navFaq: "Perguntas",
    login: "Entrar",
    dashboard: "Ir ao workspace",
    navCta: "Começar grátis",
    menuOpen: "Abrir navegação",
    menuClose: "Fechar navegação",
    heroEyebrow: "Para artistas independentes e gravadoras",
    heroTitle: "Faça o lyric video da sua música.",
    heroBody: "Você envia o áudio, a Genly escreve e sincroniza a letra, e você escolhe como fica. Revisa tudo antes de gerar e leva o vídeo, um vertical para redes e a thumbnail.",
    primaryCta: "Começar grátis",
    secondaryCta: "Tenho uma gravadora",
    heroNote: "Sem cartão · MP3 ou WAV · até cinco músicas por vez",
    pathsEyebrow: "Duas formas de trabalhar",
    pathsTitle: "Você faz ou a gente faz",
    paths: [
      { name: "Genly Platform", tag: "Para artistas e gravadoras", title: "Você faz", body: "Você envia as músicas, corrige a letra e escolhe a estética. A Genly monta os vídeos.", points: ["Vídeo, vertical e thumbnail de cada música", "Até cinco músicas por vez", "Para gravadoras: um workspace com toda a sua equipe"], cta: "Começar grátis", labelsLink: "Tem uma gravadora? A gente monta o workspace da equipe" },
      { name: "Genly Studio", tag: "Para gravadoras", title: "A gente faz", body: "Você nos manda as músicas e devolvemos os vídeos prontos para subir, com a letra revisada palavra por palavra.", points: ["Amostra grátis de 30 segundos", "Uma só pessoa cuida do lote inteiro", "Canvas do Spotify no piloto. Também oferecemos art tracks e entrega em ProRes.", "Preço conforme o volume"], cta: "Pedir minha amostra grátis", footNote: "Sem compromisso de continuar.", pricingLink: "Ver preços para gravadoras" },
    ],
    pathsNote: "Dá para combinar: você usa a Platform no dia a dia e manda os lotes grandes para o Studio.",
    proof: ["Produzimos para uma gravadora multinacional no Chile e na Argentina. Fizemos lyric videos de ", "Charly García, Mercedes Sosa, Enanitos Verdes", " e muitos outros artistas."],
    featureTag: "Feito com Genly",
    featureTitle: ["Estilos novos:", "Arco, Recorte, Perspectiva e mais"],
    featureMeta: "Lyric videos · Trechos",
    featureAlt: "Trechos de lyric videos com oito estilos de letra diferentes.",
    workEyebrow: "Nosso trabalho",
    workTitle: "Alguns lyric videos que fizemos.",
    workBody: "Para catálogos de rock argentino, folclore, pop e cuarteto. Cada música com sua estética e a letra revisada linha por linha.",
    pause: "Pausar",
    resume: "Retomar",
    artTitle: "E também art tracks",
    whyEyebrow: "Para que serve",
    whyTitle: "Por que um lyric video",
    why: [
      { title: "Mais receita no YouTube", body: "Cada lyric video oficial monetiza com anúncios e Content ID." },
      { title: "Te encontram pela letra", body: "Muita gente procura músicas por um trecho da letra. Com o vídeo, a sua música aparece." },
      { title: "Conteúdo para redes", body: "O vertical sai do mesmo vídeo, pronto para Reels, TikTok e Shorts." },
    ],
    looksEyebrow: "Estilos de letra",
    looksTitle: "Um estilo de letra para cada música.",
    looksBody: "Mudam a tipografia, a cor e a forma como cada palavra entra. Toque em um para ver.",
    looksNote: "Quadros de vídeos recentes.",
    looksGroup: "Estilos de letra",
    looks: { arco: "Arco", recorte: "Recorte", perspectiva: "Perspectiva 3D", bloque: "Bloco", romantico: "Romântico", diptico: "Díptico", duotono: "Duotom", golpe: "Golpe", cosmico: "Cósmico", cine: "Cinema" },
    lookAlt: "Estilo de letra {name}",
    directionEyebrow: "Direção visual",
    directionTitle: "O fundo você também escolhe.",
    directionBody: "São três jeitos de começar e 15 conceitos visuais para combinar com movimento, paleta e efeitos. Não são templates fechados, então cada combinação gera uma imagem diferente.",
    modes: [
      { title: "Auto", body: "Você escolhe o principal e o Genly monta uma primeira proposta." },
      { title: "Inspirado na letra", body: "O que a música diz define o que aparece na tela." },
      { title: "Meu prompt", body: "Você descreve a cena e decide se o Genly segue à risca ou completa." },
    ],
    scenesNote: "Se quiser, a música pode ser dividida em cenas com a mesma estética. Isso usa créditos extras.",
    workflowEyebrow: "Como funciona",
    workflowTitle: "Da música ao vídeo, em quatro passos",
    workflow: [
      { title: "Envie a música", body: "Um ou até cinco arquivos MP3 ou WAV no mesmo lote." },
      { title: "Revise a letra", body: "O Genly transcreve e sincroniza. Você corrige texto e tempos no editor." },
      { title: "Escolha a estética", body: "Conceito, movimento, paleta, efeitos, fonte e animação da letra." },
      { title: "Gere e baixe", body: "Você revisa o resultado e leva o vídeo, o vertical e a thumbnail." },
    ],
    outputsEyebrow: "O que você leva",
    outputsTitle: "Três arquivos por música",
    outputs: [
      { title: "Lyric video", meta: "16:9 · MP4 Full HD", body: "A música inteira com a letra sincronizada. O vídeo principal para o YouTube." },
      { title: "Vertical", meta: "9:16 · MP4 · 30 s", body: "Um trecho para Reels, Shorts ou TikTok." },
      { title: "Thumbnail", meta: "16:9 · JPG 1280×720", body: "A capa do vídeo, com a mesma estética." },
    ],
    proNote: "Contas habilitadas também podem baixar ProRes para entregas broadcast.",
    labelsEyebrow: "Para gravadoras",
    labelsTitle: "Tem uma gravadora? Conte o que você precisa.",
    labelsBody: "A gente ajuda a escolher entre Platform, Studio ou uma mistura dos dois. Se quiser ver como fica com a sua música, começamos com uma amostra grátis de 30 segundos.",
    labelsPoints: ["Genly Platform: um workspace para sua equipe, planos mensais, a linha ℗ da gravadora e API", "Genly Studio: produzimos e revisamos tudo, com preço conforme o volume", "Amostra grátis de 30 segundos, uma por gravadora"],
    formName: "Seu nome",
    formCompany: "Gravadora ou empresa",
    formEmail: "Email",
    formVolume: "Músicas por mês",
    volumeOptions: ["1 a 5", "6 a 25", "Mais de 25"],
    formMessage: "O que vocês têm pela frente? (opcional)",
    formMode: "Como você quer trabalhar?",
    modeOptions: { team: "Genly Platform: minha equipe faz", managed: "Genly Studio: vocês fazem", both: "Os dois, ou ainda não sei" },
    formSubmit: { team: "Quero o workspace para minha equipe", managed: "Pedir minha amostra grátis", both: "Quero que entrem em contato" },
    formSending: "Enviando…",
    formSent: "Pronto, recebemos. Vamos te escrever por email.",
    formError: "Não conseguimos enviar daqui. Abrimos seu email com a mensagem pronta.",
    faqEyebrow: "Perguntas",
    faqTitle: "O que mais nos perguntam",
    faqs: [
      { q: "Serve para artista independente?", a: "Sim. Você cria sua conta grátis, sem cartão, e faz sozinho na Genly Platform. Se preferir que a gente faça, fale com a gente." },
      { q: "Qual a diferença entre Platform e Studio?", a: "Na Platform o trabalho é seu, ou da sua equipe, pelo app. No Studio a gente faz: produzimos, revisamos a letra e entregamos os arquivos prontos. Dá para combinar." },
      { q: "São templates de lyric video?", a: "Não. O fundo sai do que você escolhe: conceito, movimento, paleta e efeitos. Você também pode enviar um fundo próprio." },
      { q: "Posso corrigir a letra e os tempos?", a: "Sim. Antes de gerar você edita o texto, ajusta os tempos na timeline, divide ou junta linhas e vê tudo sincronizado no preview." },
      { q: "O que posso mudar no estilo?", a: "O modo, o gênero, o conceito visual, o movimento, a paleta e suas próprias cores, os efeitos, e a fonte, o tamanho, o contraste e a animação da letra." },
      { q: "O que eu levo por música?", a: "Um lyric video Full HD 16:9, um vertical de 30 segundos e uma thumbnail JPG. O piloto do Genly Studio também inclui um Canvas do Spotify por música. Se precisar de um art track ou de entrega em ProRes, você pode pedir na consulta." },
      { q: "Posso fazer um vídeo com várias cenas?", a: "Sim. O modo multicena divide a música em partes com uma estética em comum, e você pode refazer uma cena sem mexer nas outras. Usa créditos extras." },
      { q: "Posso trabalhar várias músicas juntas?", a: "Sim. Você pode enviar até cinco arquivos MP3 ou WAV no mesmo lote e ajustar cada música separadamente." },
    ],
    finalTitle: "Teste com a sua próxima música.",
    finalBody: "Envie o áudio, escolha o estilo e revise tudo antes de gerar.",
    finalLabels: "Tem uma gravadora? Peça sua amostra grátis",
    finalCta: "Começar grátis",
    footerLine: "Lyric videos para artistas e gravadoras.",
    footerStatus: "Status do serviço",
    footerNote: "As imagens da seção de vídeos são frames de lyric videos feitos com Genly.",
  },
};

function ArrowIcon() {
  return <svg aria-hidden="true" viewBox="0 0 24 24"><path d="M5 12h14M13 6l6 6-6 6" /></svg>;
}

function CheckIcon() {
  return <svg aria-hidden="true" viewBox="0 0 24 24"><path d="m5 12 4 4L19 6" /></svg>;
}

function usePrefersReducedMotion() {
  const [reduced, setReduced] = useState(false);
  useEffect(() => {
    const query = window.matchMedia?.("(prefers-reduced-motion: reduce)");
    if (!query) return undefined;
    const onChange = () => setReduced(query.matches);
    onChange();
    query.addEventListener?.("change", onChange);
    return () => query.removeEventListener?.("change", onChange);
  }, []);
  return reduced;
}

function formatTime(seconds) {
  const whole = Math.floor(seconds);
  const cents = Math.floor((seconds - whole) * 100);
  return `${String(Math.floor(whole / 60)).padStart(2, "0")}:${String(whole % 60).padStart(2, "0")}.${String(cents).padStart(2, "0")}`;
}

// El título se ilumina palabra por palabra, como una línea de letra sincronizada.
function SyncedTitle({ text, reducedMotion }) {
  const words = text.split(/\s+/);
  const total = (words.length - 1) * 0.34 + 0.8;
  const [elapsed, setElapsed] = useState(reducedMotion ? total : 0);

  useEffect(() => {
    if (reducedMotion) {
      setElapsed(total);
      return undefined;
    }
    let frame;
    const start = performance.now();
    const tick = (now) => {
      const next = Math.min((now - start) / 1000, total);
      setElapsed(next);
      if (next < total) frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [text, total, reducedMotion]);

  return (
    <>
      <p className="hm-timecode" aria-hidden="true">
        <span>{formatTime(elapsed)}</span>
        <span className="hm-timecode__bar"><i style={{ transform: `scaleX(${elapsed / total})` }} /></span>
        <span className="hm-timecode__label">sync</span>
      </p>
      <h1 key={text} className={reducedMotion ? "" : "is-syncing"} aria-label={text}>
        {words.map((word, index) => (
          <span key={`${word}-${index}`} aria-hidden="true" className={`hm-word${index >= words.length - 2 ? " is-accent" : ""}`} style={{ "--i": index }}>
            {word}{index < words.length - 1 ? " " : ""}
          </span>
        ))}
      </h1>
    </>
  );
}

function WorkCard({ item, hidden = false }) {
  return (
    <li aria-hidden={hidden || undefined}>
      <figure className="hm-reel__item">
        <img src={`/landing/work/${item.id}-800.jpg`} alt="" width="800" height="450" loading="lazy" decoding="async" />
        <figcaption className="hm-reel__meta"><b>{item.artist}</b><span>{item.title}</span></figcaption>
      </figure>
    </li>
  );
}

export default function Landing({ lang, setLang, banner, onStart, onLogin, isLoggedIn = false }) {
  const c = COPY[lang] || COPY.es;
  const reducedMotion = usePrefersReducedMotion();
  const [menuOpen, setMenuOpen] = useState(false);
  const [activeMode, setActiveMode] = useState(1);
  const [activeLook, setActiveLook] = useState(LOOK_KEYS[0]);
  const [reelPaused, setReelPaused] = useState(false);
  const [interactive, setInteractive] = useState(false);
  useEffect(() => setInteractive(true), []);
  const [formState, setFormState] = useState("idle");
  const [workMode, setWorkMode] = useState("managed");
  const mobileNavRef = useRef(null);
  const mobileMenuRef = useRef(null);
  const mobileTriggerRef = useRef(null);
  const start = isLoggedIn ? onStart : onLogin;
  const Action = start ? "button" : "a";
  const loginProps = onLogin ? { type: "button", onClick: onLogin } : { href: "/login" };
  const startProps = start ? { type: "button", onClick: start } : { href: "/login?mode=register" };
  const [wide, setWide] = useState(false);
  useEffect(() => {
    const mq = window.matchMedia?.("(min-width: 769px)");
    const sync = () => setWide(mq ? mq.matches : window.innerWidth > 768);
    sync();
    mq?.addEventListener?.("change", sync);
    return () => mq?.removeEventListener?.("change", sync);
  }, []);
  const startLabel = isLoggedIn ? c.dashboard : c.primaryCta;

  useEffect(() => {
    document.documentElement.lang = lang;
    document.title = c.metaTitle;
    const updateMeta = (selector, value) => {
      const element = document.head.querySelector(selector);
      if (element) element.setAttribute("content", value);
    };
    updateMeta('meta[name="description"]', c.metaDescription);
    updateMeta('meta[property="og:title"]', c.metaTitle);
    updateMeta('meta[property="og:description"]', c.metaDescription);
    updateMeta('meta[name="twitter:title"]', c.metaTitle);
    updateMeta('meta[name="twitter:description"]', c.metaDescription);
  }, [c, lang]);

  useEffect(() => {
    if (!menuOpen) return undefined;
    requestAnimationFrame(() => mobileMenuRef.current?.querySelector("a, button")?.focus());
    const onKeyDown = (event) => {
      if (event.key === "Escape") {
        setMenuOpen(false);
        mobileTriggerRef.current?.focus();
      }
    };
    const onPointerDown = (event) => {
      if (!mobileNavRef.current?.contains(event.target)) setMenuOpen(false);
    };
    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("mousedown", onPointerDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("mousedown", onPointerDown);
    };
  }, [menuOpen]);

  const handleSalesSubmit = async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const payload = {
      ...entryAttribution(),
      modality: workMode === "team" ? "platform" : "studio",
      idempotency_key: form.dataset.attempt ||= crypto.randomUUID(),
      name: form.name.value.trim(),
      company: form.company.value.trim(),
      email: form.email.value.trim(),
      volume: form.volume.value,
      message: [`${c.formMode} ${c.modeOptions[workMode]}`, form.message.value.trim()].filter(Boolean).join("\n\n"),
    };
    setFormState("loading");
    try {
      const response = await fetch(`${API}/api/leads`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!response.ok || (await response.json()).ok !== true) throw new Error(`HTTP ${response.status}`);
      setFormState("sent");
      form.reset();
      delete form.dataset.attempt;
    } catch {
      setFormState("error");
      const subject = `Genly — Consulta para sellos${payload.company ? ` (${payload.company})` : ""}`;
      const body = [`Nombre: ${payload.name}`, `Empresa: ${payload.company}`, `Email: ${payload.email}`, `Canciones por mes: ${payload.volume}`, "", payload.message].join("\n");
      window.location.href = `mailto:${SALES_EMAIL}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
    }
  };

  const navLinks = [["#para-quien", c.navArtists], ["#sellos", c.navLabels], ["#videos", c.navWork], ["#estilos", c.navLooks], ["#como-funciona", c.navWorkflow], ["#preguntas", c.navFaq]];
  const languageButtons = ["es", "en", "pt"].map((code) => (
    setLang ? <button key={code} type="button" onClick={() => setLang(code)} aria-pressed={lang === code}>{code}</button>
      : <a key={code} href={pages.home[code]} hrefLang={code} aria-current={lang === code ? "page" : undefined}>{code}</a>
  ));

  return (
    <div className="hm-site">
      <a className="hm-skip" href="#main-content">{c.skip}</a>

      <header ref={mobileNavRef} className="hm-nav">
        <div className="hm-shell hm-nav__inner">
          <a href="#top" className="hm-nav__brand" aria-label="Genly"><BrandLockup size="md" priority /></a>
          <nav className="hm-nav__links" aria-label={c.navLabel}>
            {navLinks.map(([href, label]) => <a key={href} href={href}>{label}</a>)}
          </nav>
          <div className="hm-nav__actions">
            <div className="hm-language" role="group" aria-label={c.languageLabel}>{languageButtons}</div>
            {!isLoggedIn && <Action {...loginProps} className="hm-login">{c.login}</Action>}
            <Action {...startProps} className="hm-button hm-button--light hm-button--compact">{isLoggedIn ? c.dashboard : c.navCta}</Action>
          </div>
          <button ref={mobileTriggerRef} type="button" className="hm-menu-trigger" onClick={() => setMenuOpen((open) => !open)} aria-expanded={menuOpen} aria-controls="hm-mobile-menu" aria-label={menuOpen ? c.menuClose : c.menuOpen}>
            <span /><span />
          </button>
        </div>
        {menuOpen && (
          <div ref={mobileMenuRef} id="hm-mobile-menu" className="hm-mobile-menu">
            {navLinks.map(([href, label]) => <a key={href} href={href} onClick={() => setMenuOpen(false)}>{label}</a>)}
            <div className="hm-language hm-language--mobile" role="group" aria-label={c.languageLabel}>{languageButtons}</div>
            {!isLoggedIn && <Action {...loginProps} className="hm-button hm-button--ghost">{c.login}</Action>}
            <Action {...startProps} className="hm-button hm-button--light">{isLoggedIn ? c.dashboard : c.navCta}<ArrowIcon /></Action>
          </div>
        )}
      </header>

      {/* Incidente de plataforma en la home pública: quien entra durante un
          outage lo ve antes de intentar registrarse. */}
      {banner}

      <main id="main-content">
        <section id="top" className="hm-hero">
          <div className="hm-shell hm-hero__grid">
            <div className="hm-hero__copy">
              <p className="hm-eyebrow"><span className="hm-live" aria-hidden="true" />{c.heroEyebrow}</p>
              <SyncedTitle text={c.heroTitle} reducedMotion={reducedMotion} />
              <p className="hm-lead">{c.heroBody}</p>
              <div className="hm-hero__actions">
                <Action {...startProps} className="hm-button hm-button--light">{startLabel}<ArrowIcon /></Action>
                <a href={pages.studio[lang]} className="hm-button hm-button--ghost">{c.secondaryCta}</a>
              </div>
              <p className="hm-hero__note"><CheckIcon />{c.heroNote}</p>
              <p className="hm-proof">
                <span className="hm-proof__stack" aria-hidden="true">
                  {WORK[0].slice(0, 3).map((item) => <img key={item.id} src={`/landing/work/${item.id}-800.jpg`} alt="" width="46" height="46" />)}
                </span>
                <span>{c.proof[0]}<b>{c.proof[1]}</b>{c.proof[2]}</span>
              </p>
            </div>
            <figure className="hm-feature">
              <div className="hm-feature__media">
                {/* Con movimiento reducido queda la imagen fija del mismo fragmento. */}
                <video key={reducedMotion ? "still" : "motion"} src={HERO_CLIP.src} poster={wide ? HERO_CLIP.poster : "/landing/hero/estilos-genly-640.jpg"} aria-label={c.featureAlt} width="1280" height="720" controls={!wide || reducedMotion} autoPlay={wide && !reducedMotion} muted loop playsInline preload={wide && !reducedMotion ? "metadata" : "none"} />
              </div>
              <figcaption>
                <span className="hm-feature__tag"><span className="hm-live" aria-hidden="true" />{c.featureTag}</span>
                <span className="hm-feature__title"><strong>{c.featureTitle[0]}</strong> {c.featureTitle[1]}</span>
                <span className="hm-feature__meta">{c.featureMeta}</span>
              </figcaption>
            </figure>
          </div>
        </section>

        <section id="para-quien" className="hm-section hm-shell hm-paths-section" aria-labelledby="hm-paths-title">
          <p className="hm-kicker"><span>01</span>{c.pathsEyebrow}</p>
          <h2 id="hm-paths-title">{c.pathsTitle}</h2>
          <div className="hm-paths">
            {c.paths.map((path, index) => (
              <article key={path.tag} className={`hm-path${index === 1 ? " hm-path--labels" : ""}`}>
                <p className="hm-path__head"><span className="hm-path__name">{path.name}</span><span className="hm-path__tag">{path.tag}</span></p>
                <h3>{path.title}</h3>
                <p className="hm-path__body">{path.body}</p>
                <ul className="hm-checks">{path.points.map((point) => <li key={point}><CheckIcon />{point}</li>)}</ul>
                {index === 0
                  ? <Action {...startProps} className="hm-button hm-button--light hm-button--wide">{isLoggedIn ? c.dashboard : path.cta}<ArrowIcon /></Action>
                  : <a href="#sellos" onClick={() => setWorkMode("managed")} className="hm-button hm-button--ghost hm-button--wide">{path.cta}<ArrowIcon /></a>}
                <p className="hm-path__foot">
                  {path.labelsLink
                    ? <a href="#sellos" onClick={() => setWorkMode("team")} className="hm-path__link">{path.labelsLink} <span aria-hidden="true">→</span></a>
                    : <>{path.footNote}{path.pricingLink && <a href={pages.studio[lang]} className="hm-path__link hm-path__link--block">{path.pricingLink} <span aria-hidden="true">→</span></a>}</>}
                </p>
              </article>
            ))}
          </div>
          <p className="hm-paths__note">{c.pathsNote}</p>
        </section>

        <section id="videos" className="hm-reel-section" aria-labelledby="hm-work-title">
          <div className="hm-shell hm-split-head">
            <div>
              <p className="hm-kicker"><span>02</span>{c.workEyebrow}</p>
              <h2 id="hm-work-title">{c.workTitle}</h2>
            </div>
            <div>
              <p className="hm-body">{c.workBody}</p>
              <div className="hm-reel__links">
                                {!reducedMotion && <button type="button" className="hm-chip-button" aria-pressed={reelPaused} onClick={() => setReelPaused((paused) => !paused)}>{reelPaused ? c.resume : c.pause}</button>}
              </div>
            </div>
          </div>
          <div className={`hm-reel${reducedMotion ? "" : " is-moving"}${reelPaused ? " is-paused" : ""}`}>
            {WORK.map((row, rowIndex) => (
              <div key={rowIndex} tabIndex={reducedMotion ? 0 : undefined} className={`hm-reel__row${rowIndex === 1 ? " is-reverse" : ""}`}>
                <ul className="hm-reel__track">
                  {row.map((item) => <WorkCard key={item.id} item={item} />)}
                  {!reducedMotion && row.map((item) => <WorkCard key={`${item.id}-copy`} item={item} hidden />)}
                </ul>
              </div>
            ))}
          </div>
          <div className="hm-shell hm-art">
            <h3 id="hm-art-title" className="hm-art__title">{c.artTitle}</h3>
            <ul className="hm-art__grid" aria-labelledby="hm-art-title">
              {ART_TRACKS.map((item) => (
                <li key={item.id}>
                  <figure className="hm-art__item">
                    <img src={`/landing/art/${item.id}-800.jpg`} alt="" width="800" height="450" loading="lazy" decoding="async" />
                    <figcaption className="hm-art__meta"><b>{item.artist}</b><span>{item.title}</span></figcaption>
                  </figure>
                </li>
              ))}
            </ul>
          </div>
        </section>

        <section className="hm-section hm-shell hm-why" aria-labelledby="hm-why-title">
          <p className="hm-kicker"><span>03</span>{c.whyEyebrow}</p>
          <h2 id="hm-why-title">{c.whyTitle}</h2>
          <ol className="hm-why__grid">
            {c.why.map((item, index) => <li key={item.title}><span>0{index + 1}</span><h3>{item.title}</h3><p>{item.body}</p></li>)}
          </ol>
        </section>

        <section id="estilos" className="hm-section hm-shell" aria-labelledby="hm-looks-title">
          <div className="hm-split-head">
            <div>
              <p className="hm-kicker"><span>04</span>{c.looksEyebrow}</p>
              <h2 id="hm-looks-title">{c.looksTitle}</h2>
            </div>
            <p className="hm-body">{c.looksBody}</p>
          </div>
          <figure className="hm-looks">
            <div className="hm-looks__frame">
              <img src={`/landing/looks/${activeLook}.jpg`} alt={c.lookAlt.replace("{name}", c.looks[activeLook])} width="1280" height="720" loading="lazy" decoding="async" />
              <span className="hm-looks__name" aria-hidden="true">{c.looks[activeLook]}</span>
            </div>
            <figcaption className="hm-looks__bar">
              <div className="hm-looks__chips" role="group" aria-label={c.looksGroup}>
                {LOOK_KEYS.map((key) => (
                  <button key={key} type="button" aria-pressed={activeLook === key} onClick={() => setActiveLook(key)}>
                    <img src={`/landing/looks/${key}-thumb.jpg`} alt="" width="96" height="54" decoding="async" />
                    <span>{c.looks[key]}</span>
                  </button>
                ))}
              </div>
              <span className="hm-looks__note">{c.looksNote}</span>
            </figcaption>
          </figure>
        </section>

        <section className="hm-section hm-shell" aria-labelledby="hm-direction-title">
          <div className="hm-direction">
            <div>
              <p className="hm-kicker"><span>05</span>{c.directionEyebrow}</p>
              <h2 id="hm-direction-title">{c.directionTitle}</h2>
              <p className="hm-body">{c.directionBody}</p>
              <p className="hm-small">{c.scenesNote}</p>
            </div>
            <div className="hm-modes" role="group" aria-label={c.directionEyebrow}>
              {c.modes.map((mode, index) => (
                <button key={mode.title} type="button" aria-pressed={activeMode === index} onClick={() => setActiveMode(index)}>
                  <span className="hm-modes__n">0{index + 1}</span>
                  <strong>{mode.title}</strong>
                  <span>{mode.body}</span>
                </button>
              ))}
            </div>
          </div>
        </section>

        <section id="como-funciona" className="hm-paper" aria-labelledby="hm-workflow-title">
          <div className="hm-shell">
            <p className="hm-kicker"><span>06</span>{c.workflowEyebrow}</p>
            <h2 id="hm-workflow-title">{c.workflowTitle}</h2>
            <ol className="hm-steps">
              {c.workflow.map((step, index) => <li key={step.title}><span>0{index + 1}</span><h3>{step.title}</h3><p>{step.body}</p></li>)}
            </ol>
            <div className="hm-outputs">
              <div>
                <p className="hm-kicker"><span>07</span>{c.outputsEyebrow}</p>
                <h2>{c.outputsTitle}</h2>
                <p className="hm-small">{c.proNote}</p>
              </div>
              <ul>
                {c.outputs.map((output, index) => (
                  <li key={output.title}>
                    <span className={`hm-ratio hm-ratio--${index + 1}`} aria-hidden="true" />
                    <div><h3>{output.title} <small>{output.meta}</small></h3><p>{output.body}</p></div>
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </section>

        <section id="sellos" className="hm-labels" aria-labelledby="hm-labels-title">
          <div className="hm-shell hm-labels__grid">
            <div>
              <p className="hm-kicker"><span>08</span>{c.labelsEyebrow}</p>
              <h2 id="hm-labels-title">{c.labelsTitle}</h2>
              <p className="hm-body">{c.labelsBody}</p>
              <ul className="hm-checks">{c.labelsPoints.map((point) => <li key={point}><CheckIcon />{point}</li>)}</ul>
            </div>
            <form method="post" onChange={e => { delete e.currentTarget.dataset.attempt; }} onSubmit={handleSalesSubmit} className="hm-form">
              <div className="hm-form__row">
                <label><span>{c.formName}</span><input name="name" required autoComplete="name" /></label>
                <label><span>{c.formCompany}</span><input name="company" autoComplete="organization" /></label>
              </div>
              <div className="hm-form__row">
                <label><span>{c.formEmail}</span><input name="email" type="email" required autoComplete="email" /></label>
                <label><span>{c.formVolume}</span><select name="volume" defaultValue={c.volumeOptions[0]}>{c.volumeOptions.map((option) => <option key={option}>{option}</option>)}</select></label>
              </div>
              <label><span>{c.formMode}</span><select name="mode" value={workMode} onChange={(event) => setWorkMode(event.target.value)}>{Object.entries(c.modeOptions).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
              <label><span>{c.formMessage}</span><textarea name="message" rows="3" /></label>
              <button type="submit" className="hm-button hm-button--light hm-button--wide" disabled={!interactive || formState === "loading" || formState === "sent"}>{formState === "loading" ? c.formSending : c.formSubmit[workMode]}<ArrowIcon /></button>
              <div className="hm-form__status" aria-live="polite">
                {formState === "sent" && <p className="is-success">{c.formSent}</p>}
                {formState === "error" && <p className="is-error">{c.formError}</p>}
              </div>
            </form>
          </div>
        </section>

        <section id="preguntas" className="hm-section hm-shell hm-faq" aria-labelledby="hm-faq-title">
          <div>
            <p className="hm-kicker"><span>09</span>{c.faqEyebrow}</p>
            <h2 id="hm-faq-title">{c.faqTitle}</h2>
          </div>
          <div className="hm-faq__list">
            {c.faqs.map((faq) => <details key={faq.q}><summary>{faq.q}</summary><p>{faq.a}</p></details>)}
          </div>
        </section>

        <section className="hm-final">
          <div className="hm-shell">
            <h2>{c.finalTitle}</h2>
            <p className="hm-body">{c.finalBody}</p>
            <Action {...startProps} className="hm-button hm-button--light">{isLoggedIn ? c.dashboard : c.finalCta}<ArrowIcon /></Action>
            <a href="#sellos" className="hm-text-link">{c.finalLabels} <span aria-hidden="true">→</span></a>
          </div>
        </section>
      </main>

      <footer className="hm-footer">
        <div className="hm-shell hm-footer__top">
          <BrandLockup size="md" />
          <p>{c.footerLine}</p>
          <div className="hm-footer__links">
            <a href={pages.guide[lang]}>{({ es: "Guía de sincronización", en: "Lyric sync guide", pt: "Guia de sincronização" })[lang]}</a>
            <a href={pages.example[lang]}>{({ es: "Caso de Studio", en: "Studio case study", pt: "Caso do Studio" })[lang]}</a>
            <a href="/privacidad">{({ es: "Privacidad", en: "Privacy", pt: "Privacidade" })[lang]}</a>
            <a href="/status">{c.footerStatus}</a>
            <a href={`mailto:${SALES_EMAIL}`}>{SALES_EMAIL}</a>
            {!isLoggedIn && <Action {...loginProps}>{c.login}</Action>}
          </div>
        </div>
        <div className="hm-shell hm-footer__bottom">
          <span>© {new Date().getFullYear()} Genly</span>
          <span>{c.footerNote}</span>
        </div>
      </footer>
    </div>
  );
}
